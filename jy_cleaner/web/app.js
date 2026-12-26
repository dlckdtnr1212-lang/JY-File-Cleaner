/**
 * JY File Cleaner v2.6.0 — Frontend Application Logic
 * Developer: JYrun
 */

// Global State
let currentActiveNavId = 'dashboard';
let uiMessages = null;
let uiLanguageStarted = false;
let cleanerTimer = null;
let dupTimer = null;
let photoTimer = null;
let statusResetTimer = null;

let allCleanerCandidates = [];
let cleanerScanResults = null;
let cleanerCurrentPage = 0;
const cleanerPageSize = 50;
let cleanerSelectedPaths = new Set();

let downloadsScanData = null;
let downloadsScanScope = null;
let downloadsScopeVersion = 0;
let downloadsPlanData = null;
let downloadsPreviewBusy = false;
let downloadsMoving = false;
let recycleBusy = false;
const recyclePreviews = new Map();

function rememberRecyclePreview(kind, paths, result) {
  if (result.plan_id) recyclePreviews.set(kind, { paths: JSON.stringify([...paths].sort()), result });
}

async function runPlannedRecycle(kind, paths, simulate, execute, approval) {
  if (recycleBusy) return null;
  const updateButton = { cleaner: updateCleanerRecycleButton, zero: updateZeroSelectionUI,
    duplicates: updateDupDeleteButton }[kind];
  recycleBusy = true;
  updateButton();
  try {
    const remembered = recyclePreviews.get(kind);
    const preview = remembered?.paths === JSON.stringify([...paths].sort())
      ? remembered.result : await simulate(paths);
    const selected = { cleaner: cleanerSelectedPaths, zero: zeroSelectedPaths, duplicates: duplicateSelectedPaths }[kind];
    if (selected.size !== paths.length || !paths.every((path) => selected.has(path))) {
      alert(uiText("web_001", "선택 항목이 변경되었습니다. 목록을 확인한 뒤 다시 실행하세요."));
      return null;
    }
    if (preview.error || !preview.plan_id || !preview.reclaimable_count) {
      const detail = preview.blocked_files?.[0]?.reason;
      alert(preview.error || detail || uiText("web_002", "휴지통으로 이동할 수 있는 항목이 없습니다."));
      return null;
    }
    if (!confirm(uiText("web_003", "{p1}\n\n미리보기에서 이동 가능 {p2}개 · 차단 {p3}개", { p1: (approval), p2: (preview.reclaimable_count), p3: (preview.blocked_count) }))) {
      return null;
    }
    recyclePreviews.delete(kind);
    return await execute(paths, preview.plan_id);
  } catch (error) {
    alert(uiText("web_004", "휴지통 이동 중 오류가 발생했습니다. {p1}", { p1: (error) }));
    return null;
  } finally {
    recycleBusy = false;
    updateButton();
  }
}
let downloadsSelectedItems = new Set();
let isDownloadsScanning = false;

let duplicatesScanData = null;
let duplicateSelectedPaths = new Set();

let similarPhotosData = null;
let currentCompareGroupIdx = -1;

// Helper: Escape HTML to prevent XSS
function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

function escapeAttr(str) {
  if (!str) return '';
  return String(str)
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/"/g, '&quot;');
}

// -------------------------------------------------------------
// 1. Initialization & Python Bridge Guard
// -------------------------------------------------------------
let isPythonApiReady = false;

function isApiReady() {
  return Boolean(window.pywebview && window.pywebview.api);
}

function ensureApiReady(featureName) {
  if (isApiReady()) {
    isPythonApiReady = true;
    return true;
  }
  const msg = uiText("web_detail_5", "{p1}을 실행하려면 Python 백엔드 연결이 필요합니다. 잠시 후 다시 시도하거나 프로그램을 재시작해 주세요.", { p1: featureName || uiText('bridge_this_feature', '이 기능') });
  const statusTxt = document.getElementById('global-status-txt');
  if (statusTxt) statusTxt.innerText = uiText("web_005", "⚠️ 백엔드 연결 대기 중");
  alert(msg);
  return false;
}

function setGlobalStatus(text, type = 'normal', autoResetMs = 0) {
  const statusTxt = document.getElementById('global-status-txt');
  if (!statusTxt) return;
  statusTxt.innerText = uiLabel(text);
  document.getElementById('global-badge').dataset.tone = type;
  if (statusResetTimer) {
    clearTimeout(statusResetTimer);
    statusResetTimer = null;
  }
  if (autoResetMs > 0) {
    statusResetTimer = setTimeout(() => {
      if (!cleanerTimer && !dupTimer && !photoTimer) {
        statusTxt.innerText = uiText("web_006", "준비 완료");
        document.getElementById('global-badge').dataset.tone = 'normal';
      }
    }, autoResetMs);
  }
}

function setScanMeter(bar, state, percent = null) {
  const track = bar.parentElement;
  track.dataset.progress = state;
  bar.style.width = percent === null ? '' : `${percent}%`;
  track.setAttribute('role', 'progressbar');
  track.setAttribute('aria-label', uiText("web_007", "검사 진행 상태"));
  if (percent === null) track.removeAttribute('aria-valuenow');
  else track.setAttribute('aria-valuenow', percent);
}

function initPureUi() {
  // 순수 프론트엔드 UI 초기화 (Python API 연결 여부와 무관하게 실행)
  const temporary = new Option('임시·잔여 후보 (등급 유지)', 'TEMPORARY');
  temporary.dataset.uiText = 'web_detail_10';
  document.getElementById('c-filter-select')?.add(temporary);
  const statusTxt = document.getElementById('global-status-txt');
  if (statusTxt && !isApiReady()) {
    statusTxt.innerText = uiText("web_008", "화면 준비 완료 (백엔드 연결 확인 중...)");
  }
}

function initPythonBridge() {
  if (!isApiReady()) return;
  isPythonApiReady = true;

  const statusTxt = document.getElementById('global-status-txt');
  if (statusTxt) {
    statusTxt.innerText = uiText("web_009", "준비 완료");
  }
  installFolderQuickAccess();
  installListingActions();
  installFileSearchFilter();
  installFileVersions();
  installRelatedDocuments();
  installExternalCopy();
  installFolderSnapshot();
  const languageReady = initUiLanguage();
  void languageReady.then(syncSearchToolTransfer);

  pywebview.api.get_init_paths()
    .then((paths) => {
      if (!paths) return;
      const defaults = {
        'cleaner-path': paths.home, 'dup-folder-input': paths.home, 'rename-dir-input': paths.home,
        'diff-tgt-input': paths.home, 'dl-folder-input': paths.downloads,
        'photo-folder-input': paths.pictures, 'conv-dir-input': paths.pictures,
      };
      for (const [id, path] of Object.entries(defaults)) {
        const field = document.getElementById(id);
        if (path && !field.value) field.value = path;
      }
    })
    .catch((err) => {
      console.error('get_init_paths failed:', err);
      if (statusTxt) statusTxt.innerText = uiText("web_010", "⚠️ 기본 경로 로드 실패 (수동 지정 가능)");
    });

  refreshDashboardSummary(languageReady);
  if (!updateCheckScheduled) {
    updateCheckScheduled = true;
    Promise.resolve(languageReady).then(() => setTimeout(() => checkProgramUpdate(false), 350));
  }
  if (document.getElementById('protected-folders').open) refreshProtectedFolders();
  if (document.getElementById('cleanup-history').open) loadCleanupHistory();
}

let updateCheckScheduled = false;
let updateCheckStarted = false;
let updateDownloading = false;
let offeredUpdate = null;

const updateMessages = {
  target_exists: ['update_target_exists', '새 버전 폴더가 이미 있습니다. 기존 폴더를 보존했습니다. 폴더 내용을 확인한 뒤 공식 ZIP을 다른 전용 폴더에 풀어 사용할 수 있습니다.'],
  incomplete: ['update_incomplete', '설치가 중단되었습니다. 기존 설치는 보존되며 미완성 폴더에는 실행 파일이 활성화되지 않습니다. 새 버전 전용 폴더를 확인하세요.'],
  cleanup: ['update_cleanup', '임시 다운로드 폴더를 정리하지 못했습니다. 기존 폴더는 보존됩니다.'],
  installed_cleanup: ['update_installed_cleanup', '새 버전을 별도 폴더에 설치했습니다. 임시 다운로드 폴더 정리에 실패했습니다. 작업을 마치고 정상 종료하면 새 버전이 열립니다.'],
  current: ['update_current', '최신 정식 버전을 사용 중입니다.'],
  checking: ['update_checking', '공식 GitHub에서 업데이트를 확인하는 중입니다.'],
  downloading: ['update_downloading', '공식 ZIP을 내려받아 검증하는 중입니다.'],
  prepared: ['update_prepared', '검증을 마쳤습니다. 승인하면 새 버전을 전용 폴더에 설치하고 기존 폴더를 보존합니다.'],
  cancelled: ['update_cancelled', '업데이트를 취소했습니다.'],
  waiting: ['update_waiting', '새 버전을 별도 폴더에 설치했습니다. 기존 폴더는 보존했습니다. 작업을 마치고 앱을 정상 종료하면 새 버전이 열립니다. 바로가기는 새 폴더의 JY_File_Cleaner.exe를 대상으로 직접 만드세요.'],
  unavailable: ['update_unavailable', '업데이트를 확인하거나 준비할 수 없습니다. 기존 기능은 계속 사용할 수 있습니다.'],
  invalid_release: ['update_invalid_release', '공식 정식 배포본 정보를 확인할 수 없습니다.'],
  checksum: ['update_checksum', '공식 SHA-256을 확인할 수 없어 설치를 중단했습니다.'],
  invalid_zip: ['update_invalid_zip', '배포 ZIP의 구성 또는 경로가 안전하지 않습니다.'],
  invalid_product: ['update_invalid_product', '배포본의 제품 또는 버전 정보를 확인할 수 없습니다.'],
  busy: ['update_busy', '이미 업데이트 작업이 진행 중입니다.'],
  unsafe_path: ['update_unsafe_path', '설치 폴더가 공식 배포본과 일치하지 않아 교체할 수 없습니다. 사용자 파일은 별도 폴더에 보관하고, 공식 ZIP 전체를 새 전용 폴더에 압축 해제한 뒤 그곳에서 실행하세요.'],
  space: ['update_space', '다운로드와 새 버전 설치에 필요한 여유 공간이 부족합니다.'],
  worker: ['update_worker', '교체 프로세스가 준비 중이거나 시작되지 않았습니다. 상태 안내 없이 앱을 종료하지 마세요.'],
  source: ['update_source', '설치는 압축을 풀어 실행한 공식 EXE에서 사용할 수 있습니다.'],
};

function programUpdateStatus(state) {
  const [key, text] = updateMessages[state] || updateMessages.unavailable;
  document.getElementById('update-status').textContent = uiText(key, text);
}

async function checkProgramUpdate(manual) {
  const api = window.pywebview?.api;
  const button = document.getElementById('update-check');
  if (!api?.check_update || button.disabled || (!manual && updateCheckStarted)) return;
  updateCheckStarted = true;
  button.disabled = true;
  if (manual) programUpdateStatus('checking');
  try {
    const update = await api.check_update();
    if (update.state !== 'available') {
      if (manual) programUpdateStatus(update.state);
      return;
    }
    offeredUpdate = update;
    document.getElementById('update-versions').textContent = uiText(
      'update_versions', '현재 {current} · 최신 {latest}', update);
    document.getElementById('update-notes').textContent =
      update.notes || uiText('update_no_notes', '변경 사항이 제공되지 않았습니다.');
    document.getElementById('update-prepare').disabled = !update.can_install;
    document.getElementById('update-details').hidden = false;
    document.getElementById('update-banner').hidden = false;
    if (!update.can_install) programUpdateStatus('source');
    else document.getElementById('update-status').textContent = '';
  } catch {
    if (manual) programUpdateStatus('unavailable');
  } finally {
    button.disabled = false;
  }
}

async function prepareProgramUpdate() {
  if (!offeredUpdate?.can_install) return;
  const button = document.getElementById('update-prepare');
  button.disabled = true;
  document.getElementById('update-check').disabled = true;
  document.getElementById('update-later').textContent = uiText('update_cancel', '취소');
  updateDownloading = true;
  programUpdateStatus('downloading');
  try {
    const result = await pywebview.api.prepare_update(offeredUpdate.latest);
    if (result.state === 'prepared') document.getElementById('update-install').hidden = false;
    else {
      document.getElementById('update-check').disabled = false;
      button.disabled = false;
    }
    programUpdateStatus(result.state);
  } catch {
    programUpdateStatus('unavailable');
    document.getElementById('update-check').disabled = false;
    button.disabled = false;
  } finally {
    updateDownloading = false;
    document.getElementById('update-later').textContent = uiText('update_later', '나중에');
  }
}

async function deferProgramUpdate() {
  try {
    const result = await pywebview.api.cancel_update();
    if (result.state === 'waiting') return;
    if (result.state !== 'cancelled') {
      programUpdateStatus(result.state);
      return;
    }
    document.getElementById('update-details').hidden = true;
    document.getElementById('update-install').hidden = true;
    document.getElementById('update-banner').hidden = true;
    if (!updateDownloading) document.getElementById('update-check').disabled = false;
    document.getElementById('update-later').textContent = uiText('update_later', '나중에');
    programUpdateStatus('cancelled');
  } catch {
    programUpdateStatus('unavailable');
  }
}

async function queueProgramUpdate() {
  const button = document.getElementById('update-install');
  const later = document.getElementById('update-later');
  button.disabled = true;
  later.textContent = uiText('update_cancel', '취소');
  try {
    const result = await pywebview.api.queue_update();
    programUpdateStatus(result.state);
    if (result.state === 'waiting' || result.state === 'installed_cleanup') {
      document.getElementById('update-folder').hidden = false;
      later.hidden = true;
      return;
    }
  } catch {
    programUpdateStatus('unavailable');
  }
  document.getElementById('update-check').disabled = false;
  document.getElementById('update-prepare').disabled = false;
  button.hidden = true;
  later.textContent = uiText('update_later', '나중에');
  button.disabled = later.disabled = false;
}

async function openProgramUpdateFolder() {
  try {
    const result = await pywebview.api.open_update_folder();
    if (result.state !== 'opened') programUpdateStatus(result.state);
  } catch {
    programUpdateStatus('unavailable');
  }
}

function uiText(key, fallback, values) {
  let template = uiMessages?.[key] ?? fallback;
  if (!values) return template;
  const fields = /\{([A-Za-z][A-Za-z0-9]*)\}/g;
  if ([...template.matchAll(fields)].some(([, name]) => !Object.hasOwn(values, name))) template = fallback;
  return template.replace(fields, (token, name) => Object.hasOwn(values, name) ? values[name] : token);
}

function uiLabel(value) {
  return typeof value === 'string' ? uiText('value:' + value, value) : value;
}

function localizeStaticUi() {
  const walker = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_COMMENT);
  for (let marker = walker.nextNode(); marker; marker = walker.nextNode()) {
    const node = marker.nextSibling;
    const key = marker.data.startsWith('ui:') ? marker.data.slice(3) : '';
    if (node?.nodeType === Node.TEXT_NODE && Object.hasOwn(uiMessages, key)) {
      node.data = node.data.replace(/^(\s*)[\s\S]*?(\s*)$/, (_, before, after) => before + uiMessages[key] + after);
    }
  }
  for (const attribute of ['title', 'placeholder', 'aria-label', 'alt']) {
    const binding = 'data-ui-' + attribute;
    for (const element of document.querySelectorAll('[' + binding + ']')) {
      const key = element.getAttribute(binding);
      element.setAttribute(attribute, uiText(key, element.getAttribute(attribute)));
    }
  }
}

async function initUiLanguage() {
  if (uiLanguageStarted) return;
  uiLanguageStarted = true;
  const select = document.getElementById('ui-language');
  const save = document.getElementById('ui-language-save');
  const status = document.getElementById('ui-language-status');
  if (!select || !save || !status || typeof pywebview.api.get_ui_language !== 'function') return;
  try {
    const settings = await pywebview.api.get_ui_language();
    if (settings.issue) {
      status.textContent = '언어 설정 또는 사전을 읽을 수 없어 한국어를 사용합니다.';
      return;
    }
    select.value = settings.language;
    if (settings.language === 'en') {
      uiMessages = settings.messages;
      localizeStaticUi();
      for (const element of document.querySelectorAll('[data-ui-text]')) {
        element.textContent = uiText(element.dataset.uiText, element.textContent);
        const nav = element.closest('.nav-item');
        if (nav) nav.title = element.textContent;
      }
      const heading = document.getElementById('page-title');
      heading.textContent = uiText('nav_' + currentActiveNavId, heading.textContent);
      const description = document.getElementById('page-description');
      description.textContent = uiText('nav_desc_' + currentActiveNavId, description.textContent);
      const bridgeStatus = document.getElementById('global-status-txt');
      if (bridgeStatus?.textContent === '준비 완료') bridgeStatus.textContent = uiText('web_009', '준비 완료');
      document.documentElement.lang = 'en';
    } else {
      uiMessages = Object.fromEntries(Object.entries(settings.messages)
        .filter(([key]) => key.startsWith('search_tool_') || key.startsWith('health_') || key.startsWith('backup_')));
      for (const element of document.querySelectorAll('[data-ui-text^="health_"]')) {
        element.textContent = uiText(element.dataset.uiText, element.textContent);
      }
    }
    select.disabled = save.disabled = false;
    save.onclick = async () => {
      select.disabled = save.disabled = true;
      try {
        const result = await pywebview.api.save_ui_language(select.value);
        if (result.saved) {
          status.textContent = uiText('language_saved', '언어를 저장했습니다. 앱을 다시 시작하면 적용됩니다.');
          return;
        }
        status.textContent = uiText('language_write_failed', '언어를 저장할 수 없습니다. 기존 설정을 유지합니다.');
      } catch {
        status.textContent = uiText('language_write_failed', '언어를 저장할 수 없습니다. 기존 설정을 유지합니다.');
      } finally {
        select.disabled = save.disabled = false;
      }
    };
  } catch {
    status.textContent = '언어 설정에 연결할 수 없어 한국어를 사용합니다.';
  }
}

let protectedFoldersBusy = false;
let cleanupHistoryRequest = 0;
let moveRestoreBusy = false;

window.addEventListener('DOMContentLoaded', initPureUi);
window.addEventListener('pywebviewready', initPythonBridge);

// pywebviewready가 이미 발생한 뒤 스크립트가 로드된 경우 즉시 연결
if (isApiReady()) {
  initPythonBridge();
}

function renderProtectedFolders(result, message = '') {
  const status = document.getElementById('protected-folders-status');
  status.textContent = result.error || message || (result.folders.length ? '' : uiText("web_013", "등록된 폴더가 없습니다."));
  if (result.error) return;

  const list = document.getElementById('protected-folders-list');
  list.replaceChildren();
  for (const path of result.folders) {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-outline btn-sm';
    button.textContent = uiText("web_014", "해제");
    button.setAttribute('aria-label', uiText("web_015", "{p1} 보호 해제", { p1: (path) }));
    button.onclick = () => changeProtectedFolder(path, false);
    item.append(button, ` ${path}`);
    list.append(item);
  }
}

async function refreshProtectedFolders() {
  if (!isApiReady() || protectedFoldersBusy) return;
  protectedFoldersBusy = true;
  try {
    renderProtectedFolders(await pywebview.api.get_protected_folders());
  } catch (err) {
    renderProtectedFolders({ error: uiText("web_detail_22", "보호 폴더 조회 실패 ({p1})", { p1: (err) }) });
  } finally {
    protectedFoldersBusy = false;
  }
}

async function changeProtectedFolder(path, register) {
  if (!isApiReady() || protectedFoldersBusy) return;
  if (!register && !confirm(uiText('protection_remove_prompt', '이 폴더의 사용자 지정 보호를 해제하시겠습니까?\n{path}', { path }))) return;
  protectedFoldersBusy = true;
  try {
    const result = await pywebview.api.set_protected_folder(path, register);
    if (result.changed) invalidateFileSearchFilter();
    const message = result.changed
      ? (register ? uiText('protection_registered', '보호 폴더를 등록했습니다.')
        : uiText('protection_removed', '사용자 지정 보호를 해제했습니다.'))
      : (register ? uiText('protection_already_registered', '이미 등록된 폴더입니다.')
        : uiText('protection_not_registered', '등록된 사용자 지정 보호 폴더가 없습니다.'));
    renderProtectedFolders(result, message);
    if (register && !result.error) document.getElementById('protected-folder-path').value = '';
  } catch (err) {
    renderProtectedFolders({ error: uiText("web_detail_28", "보호 폴더 변경 실패 ({p1})", { p1: (err) }) });
  } finally {
    protectedFoldersBusy = false;
  }
}

function cleanupCountText(counts) {
  return ['성공', '보호', '건너뜀', '실패'].map((status) => uiText('count_labeled', '{label} {count}개', {
    label: uiLabel(status), count: counts[status] || 0,
  })).join(' · ');
}

function cleanupByteText(bytes) {
  return bytes === null ? uiText("web_detail_34", "측정 불가") : `${bytes.toLocaleString('ko-KR')} B`;
}

async function loadCleanupHistory(previous = [], before = null) {
  if (!isApiReady()) return;
  const request = ++cleanupHistoryRequest;
  const status = document.getElementById('cleanup-history-status');
  const newer = document.getElementById('cleanup-history-newer');
  const older = document.getElementById('cleanup-history-older');
  newer.disabled = older.disabled = true;
  status.textContent = uiText("web_016", "정리 작업 이력을 불러오는 중…");
  try {
    const result = await pywebview.api.get_cleanup_history(before);
    if (request !== cleanupHistoryRequest) return;
    if (result.error) throw new Error(result.error);
    const body = document.getElementById('cleanup-history-rows');
    body.replaceChildren();
    const counts = {};
    const shownMoveJobs = new Set();
    let moved = 0;
    let copied = 0;
    let cleaned = 0;
    let unknown = 0;
    for (const entry of result.entries) {
      counts[entry.outcome] = (counts[entry.outcome] || 0) + 1;
      if (entry.bytes === null) unknown++;
      else if (entry.effect === 'move') moved += entry.bytes;
      else if (entry.effect === 'copy') copied += entry.bytes;
      else cleaned += entry.bytes;

      const row = body.insertRow();
      const time = new Date(entry.time);
      const values = [
        Number.isNaN(time.getTime()) ? entry.time : time.toLocaleString('ko-KR'),
        entry.transfer ? `${uiLabel(entry.kind)} · ${uiLabel(entry.transfer.operation)}` : uiLabel(entry.kind), entry.path || '—', entry.destination || '—',
        cleanupByteText(entry.bytes), uiLabel(entry.outcome), uiLabel(entry.detail) || '—'
      ];
      for (const value of values) {
        const cell = row.insertCell();
        cell.textContent = value;
        cell.style.overflowWrap = 'anywhere';
      }
      if (entry.effect === 'move') {
        const actions = row.cells[6];
        const state = entry.restore_state;
        const detail = uiLabel(entry.restore_block) || (state && [uiLabel(state.status), uiLabel(state.detail)].filter(Boolean).join(' · '));
        if (detail) {
          const note = document.createElement('div');
          note.textContent = detail;
          actions.append(note);
        }
        const addPreviewButton = (label, itemId) => {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'btn btn-outline btn-sm';
          button.textContent = label;
          button.onclick = () => showMoveRestorePreview(entry.move.job_id, itemId);
          actions.append(button);
        };
        if (entry.move && !entry.restore_block && state?.status !== '복원 완료') {
          addPreviewButton(uiText("web_detail_37", "파일 복원 미리보기"), entry.move.item_id);
        }
        if (entry.move && !shownMoveJobs.has(entry.move.job_id)) {
          shownMoveJobs.add(entry.move.job_id);
          addPreviewButton(uiText("web_detail_38", "작업 복원 미리보기"), null);
        }
      } else if (entry.effect === 'copy' && entry.restore_block) {
        const note = document.createElement('div');
        note.textContent = uiLabel(entry.restore_block);
        row.cells[6].append(note);
      }
    }
    const summary = result.entries.length
      ? uiText("web_detail_39", "이 페이지 · {p1} · 이동량 {p2} · 정리량 {p3} · 실제 확보 용량 미측정", { p1: (cleanupCountText(counts)), p2: (cleanupByteText(moved)), p3: (cleanupByteText(cleaned)) })
      : uiText("web_detail_40", "표시할 정리 작업 이력이 없습니다.");
    const copySummary = result.entries.some(entry => entry.effect === 'copy') ? uiText("web_detail_41", " · 복사량 {p1}", { p1: (cleanupByteText(copied)) }) : '';
    const missingSizes = unknown ? uiText("web_detail_42", " · 용량을 확인하지 못한 항목 {p1}개", { p1: (unknown) }) : '';
    const damaged = result.damaged_records ? uiText("web_detail_43", " · 읽을 수 없는 로그 {p1}건", { p1: (result.damaged_records) }) : '';
    status.textContent = summary + copySummary + missingSizes + damaged;
    newer.disabled = previous.length === 0;
    newer.onclick = () => loadCleanupHistory(previous.slice(0, -1), previous.at(-1));
    older.disabled = result.next_before === null;
    older.onclick = () => loadCleanupHistory([...previous, before], result.next_before);
  } catch (error) {
    if (request !== cleanupHistoryRequest) return;
    document.getElementById('cleanup-history-rows').replaceChildren();
    status.textContent = error.message || String(error);
  }
}

async function showMoveRestorePreview(jobId, itemId) {
  if (moveRestoreBusy) return;
  const history = document.getElementById('cleanup-history');
  history.querySelector('#move-restore-preview')?.remove();
  const panel = document.createElement('section');
  panel.id = 'move-restore-preview';
  panel.className = 'help-section-card';
  history.querySelector('#cleanup-history-status').after(panel);
  const heading = document.createElement('h4');
  heading.textContent = itemId ? uiText("web_017", "파일 복원 미리보기") : uiText("web_018", "작업 복원 미리보기");
  const status = document.createElement('p');
  status.setAttribute('role', 'status');
  status.textContent = uiText("web_019", "복원할 파일을 확인하는 중…");
  panel.append(heading, status);
  moveRestoreBusy = true;
  try {
    const preview = await pywebview.api.preview_move_restore(jobId, itemId);
    if (preview.error) throw new Error(preview.error);
    status.textContent = uiText("web_020", "복원 가능 {p1}개 · 결과 확인 {p2}개", { p1: (preview.eligible_count), p2: (preview.entries.length - preview.eligible_count) });
    if (preview.history_error) status.textContent += ` · ${preview.history_error}`;
    const table = document.createElement('table');
    table.className = 'data-table';
    const header = table.createTHead().insertRow();
    for (const label of ['현재 경로', '복원 위치', '상태', '상세']) {
      const cell = document.createElement('th');
      cell.textContent = uiLabel(label);
      header.append(cell);
    }
    const body = table.createTBody();
    const rows = new Map();
    for (const entry of preview.entries) {
      const row = body.insertRow();
      rows.set(entry.item_id, row);
      for (const value of [entry.current, entry.original, uiLabel(entry.status), uiLabel(entry.detail)]) {
        const cell = row.insertCell();
        cell.style.overflowWrap = 'anywhere';
        cell.textContent = value || '—';
      }
    }
    const scroll = document.createElement('div');
    scroll.style.overflow = 'auto';
    scroll.style.maxHeight = '22rem';
    scroll.append(table);
    panel.append(scroll);
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'btn btn-outline btn-sm';
    close.textContent = uiText("web_021", "닫기");
    close.onclick = () => panel.remove();
    panel.append(close);
    panel.scrollIntoView({ block: 'nearest' });
    if (!preview.plan_id) return;
    const approve = document.createElement('button');
    approve.type = 'button';
    approve.className = 'btn btn-primary btn-sm';
    approve.textContent = uiText("web_022", "복원 실행");
    approve.onclick = async () => {
      if (moveRestoreBusy || !confirm(uiText("web_023", "미리보기에서 복원 가능한 파일 {p1}개를 원래 위치로 되돌릴까요?", { p1: (preview.eligible_count) }))) return;
      moveRestoreBusy = true;
      approve.disabled = close.disabled = true;
      status.textContent = uiText("web_024", "파일을 복원하는 중…");
      try {
        const result = await pywebview.api.execute_move_restore(preview.plan_id);
        if (result.error) throw new Error(result.error);
        for (const entry of result.entries) {
          const row = rows.get(entry.item_id);
          row.cells[2].textContent = uiLabel(entry.status);
          row.cells[3].textContent = uiLabel(entry.detail);
        }
        status.textContent = uiText("web_025", "이번 실행에서 {p1}개 복원 · 파일별 결과를 확인하세요.", { p1: (result.restored) });
        showCleanupHistoryResult(result);
      } catch (error) {
        status.textContent = error.message || String(error);
      } finally {
        close.disabled = false;
        moveRestoreBusy = false;
      }
    };
    panel.insertBefore(approve, close);
  } catch (error) {
    status.textContent = error.message || String(error);
  } finally {
    moveRestoreBusy = false;
  }
}

function showCleanupHistoryResult(result) {
  if (result.history_error) {
    const warning = document.getElementById('cleanup-history-save-error');
    warning.textContent = result.history_error;
    warning.hidden = false;
  }
  if (document.getElementById('cleanup-history').open) loadCleanupHistory();
}

function refreshDashboardSummary(languageReady) {
  if (!isApiReady()) return;
  pywebview.api.get_dashboard_summary()
    .then(async (data) => {
      if (!data) return;
      if (languageReady) await languageReady;
      document.getElementById('dash-safe-size').innerText = data.safe_size || '0 B';
      document.getElementById('dash-safe-count').innerText = uiText("web_026", "{p1}개 파일", { p1: (data.safe_count || 0) });
      document.getElementById('dash-review-size').innerText = data.review_size || '0 B';
      document.getElementById('dash-review-count').innerText = uiText("web_027", "{p1}개 파일", { p1: (data.review_count || 0) });
      document.getElementById('dash-large-size').innerText = data.large_size || '0 B';
    })
    .catch((err) => {
      console.error('refreshDashboardSummary failed:', err);
    });
}

// -------------------------------------------------------------
// 2. Navigation & View Switching
// -------------------------------------------------------------
function switchNav(navId, element) {
  if (currentActiveNavId === 'pdf' && navId !== 'pdf') clearPdfPasswordFields();
  if (navId !== currentActiveNavId) document.querySelector('.content-area').scrollTop = 0;
  currentActiveNavId = navId;
  document.querySelectorAll('.nav-item').forEach((el) => {
    el.classList.remove('active');
    el.removeAttribute('aria-current');
  });
  const activeNav = element || document.querySelector(`.nav-item[onclick*="${navId}"]`);
  if (activeNav) {
    activeNav.classList.add('active');
    activeNav.setAttribute('aria-current', 'page');
  }

  document.querySelectorAll('.view-panel').forEach((panel) => panel.classList.remove('active'));
  const target = document.getElementById(`view-${navId}`);
  if (target) target.classList.add('active');
  if (navId === 'diff') document.getElementById('folder-snapshot')?.dispatchEvent(new Event('snapshotrefresh'));

  const pages = {
    dashboard: ['통합 대시보드', '검사 결과를 확인하고 자주 쓰는 도구를 실행합니다.'],
    cleaner: ['디스크·파일 정리', '검사 범위의 용량을 분석하고 정리할 항목을 확인합니다.'],
    downloads: ['스마트 파일 정리', '폴더를 선택하고 확장자별 이동 목적지를 확인합니다.'],
    duplicates: ['중복 파일 정밀 탐색', 'SHA-256 해시로 내용이 동일한 파일을 찾아 사본을 검토합니다.'],
    photos: ['유사 사진 탐색', '시각적으로 비슷한 사진을 대조합니다. 필요하면 회전한 사본도 비교합니다.'],
    tools: ['파일 편의 도구', '이름 변경, 사진 편집·정보 확인, 인코딩 변환, 손상 검사와 수동 백업을 실행합니다.'],
    pdf: ['PDF·문서 도구', 'PDF의 페이지를 편집하고 사진 변환, 용량 줄이기, 텍스트 추출과 비밀번호 작업을 실행합니다.'],
    diff: ['백업·폴더 비교', '폴더 두 곳 또는 ZIP과 폴더의 파일을 선택한 비교 방식으로 확인합니다.'],
    about: ['설명서 및 안전 정보', '사용 방법과 파일 처리 보호 정책을 확인합니다.'],
  };
  const [title, description] = pages[navId] || ['JY File Cleaner', ''];
  document.getElementById('page-title').textContent = uiText('nav_' + navId, title);
  document.getElementById('page-description').textContent = uiText('nav_desc_' + navId, description);
  const icon = activeNav?.querySelector('.nav-icon');
  const pageIcon = document.getElementById('page-icon');
  pageIcon.textContent = icon?.textContent || '';
  pageIcon.classList.toggle('icon-duplicates', icon?.classList.contains('icon-duplicates') ?? false);

  // 메뉴 전환 시 활성 검사 작업이 없는 경우 전역 상태 텍스트 즉시 정리
  if (!cleanerTimer && !dupTimer && !photoTimer) {
    setGlobalStatus('준비 완료');
  }
}

const pdfMergeInputs = [];
const pdfPhotoInputs = [];
const stitchInputs = [];
const privacyInputs = [];
const photoRotationInputs = [];
let photoRotationPreview = '';
let stitchPreview = '';
let pdfMergeBusy = false;
let pdfMergeJob = '';
let pdfSplitPreview = null;
let pdfRenderPreview = null;
let pdfEditPreview = null;
let pdfOrderSourceId = '';
let pdfOrderPreview = '';
let pdfOrderPages = [];

const pdfMergeErrors = {
  count: 'PDF 파일을 2~32개 선택하세요.',
  path: '올바른 PDF 파일과 저장 위치를 선택하세요.',
  protected: '보호된 파일 또는 폴더는 사용할 수 없습니다.',
  link: '링크, 정션 또는 일반 파일이 아닌 경로는 사용할 수 없습니다.',
  changed: '입력 파일 또는 저장 폴더가 변경되었습니다. 다시 선택하세요.',
  same: '같은 파일을 두 번 선택하거나 원본에 저장할 수 없습니다.',
  exists: '이미 같은 이름의 파일이 있습니다. 다른 이름을 선택하세요.',
  space: '저장 공간이 부족합니다.',
  limit: '입력 128 MiB, 결과 1,000쪽 또는 문서 자원 한도를 초과했습니다.',
  encrypted: '암호화된 PDF는 처리할 수 없습니다.',
  unsupported: '양식, 서명, 첨부 또는 활성 요소가 있는 PDF는 처리할 수 없습니다.',
  invalid: '손상되었거나 읽을 수 없는 PDF입니다.',
  dependency: 'PDF 도구 구성 요소를 불러올 수 없습니다.',
  password_dependency: 'PDF 암호화 구성 요소를 불러올 수 없습니다.',
  password_length: '비밀번호를 UTF-8 기준 1~127바이트로 입력하세요.',
  password_match: '비밀번호와 확인 입력이 일치하지 않습니다.',
  password_wrong: 'PDF 비밀번호가 올바르지 않습니다.',
  password_owner: '편집이 제한된 PDF입니다. 소유자 비밀번호를 입력하세요.',
  password_authority: 'PDF 비밀번호를 제거할 권한이 있는지 확인하세요.',
  password_format: '비밀번호 제거는 AES-256 R5 또는 R6 PDF에서 지원합니다.',
  password_storage: '암호 없는 사본은 접근 권한을 적용할 수 있는 로컬 드라이브에 저장하세요.',
  password_verify: '암호 상태 또는 문서 내용이 일치하는지 확인하지 못했습니다.',
  text_limit: '텍스트 추출 한도를 초과했습니다. 페이지 범위를 줄이세요.',
  text_features: '지원하지 않는 PDF 스트림 또는 양식 구조가 있습니다.',
  text_none: '복사하거나 저장할 텍스트가 없습니다.',
  text_verify: '저장할 TXT 내용을 검증하지 못했습니다.',
  text_clipboard: '클립보드에 텍스트를 복사할 수 없습니다.',
  encoding_path: '텍스트 파일과 사본 저장 위치를 확인하세요.',
  encoding_format: 'TXT·CSV·TSV·LOG 형식을 사용하고, 사본은 원본 확장자로 저장하세요.',
  encoding_choice: '지원하는 원본과 대상 인코딩을 선택하세요.',
  encoding_choose: 'BOM이 없습니다. 원본 인코딩을 직접 선택한 뒤 미리보기를 확인하세요.',
  encoding_bom_unsupported: 'UTF-32 BOM은 지원하지 않습니다.',
  encoding_bom_mismatch: '원본 BOM이 선택한 인코딩과 일치하지 않습니다.',
  encoding_bom_duplicate: '원본 시작 부분에 BOM이 중복되어 있습니다.',
  encoding_decode: '선택한 원본 인코딩으로 파일을 읽을 수 없습니다.',
  encoding_encode: '대상 인코딩으로 표현할 수 없는 문자가 있습니다.',
  encoding_roundtrip: '인코딩 왕복에서 원본 바이트 또는 문자가 일치하지 않습니다.',
  encoding_binary: '바이너리 서명 또는 텍스트로 허용하지 않는 제어문자가 있습니다.',
  encoding_limit: '입력 바이트, 문자 수 또는 출력 바이트 한도를 초과했습니다.',
  encoding_verify: '저장한 사본의 바이트를 검증하지 못했습니다.',
  busy: 'PDF 작업이 이미 진행 중입니다.',
  missing: 'PDF 작업을 찾을 수 없습니다.',
  io: '파일을 열거나 저장할 수 없습니다. 경로 및 권한을 확인하세요.',
  angle: '회전 각도는 90°, 180°, 270° 중 하나를 선택하세요.',
  page_range: '문서 범위 안에서 1부터 시작하는 페이지 번호를 입력하세요. 예: 1, 3-5',
  split_overlap: '중복되거나 겹치는 구간이 있습니다.',
  split_order: '구간을 페이지 번호가 작은 순서대로 입력하세요.',
  split_count: '한 번에 최대 200개의 PDF를 저장할 수 있습니다.',
  page_operation: '추출 또는 삭제를 선택하세요.',
  page_order: '원본 페이지를 빠짐없이 한 번씩 포함해야 합니다.',
  compress_features: '링크·주석·북마크가 있거나 구조 보존을 확인할 수 없는 PDF입니다.',
  compress_verify: '압축 전후 문서의 내용과 구조가 일치하는지 확인하지 못했습니다.',
  render_dependency: 'Windows PDF 렌더러를 불러올 수 없습니다.',
  render_runtime: '현재 실행 중인 CLR에서 Windows PDF 렌더러를 사용할 수 없습니다.',
  render_native: 'Windows PDF 렌더러가 문서 또는 페이지를 읽지 못했습니다.',
  render_count: '한 번에 최대 200쪽을 이미지로 저장할 수 있습니다.',
  render_format: 'JPG 또는 PNG를 선택하세요.',
  render_scale: '기본, 150% 또는 200% 해상도를 선택하세요.',
  render_limit: '페이지 픽셀 수 또는 출력 파일 용량이 처리 한도를 초과했습니다.',
  render_verify: '저장할 이미지의 크기나 형식을 확인하지 못했습니다.',
  empty_pdf: '모든 페이지를 삭제할 수 없습니다. 저장할 페이지가 한 쪽 이상 필요합니다.',
  photo_count: '사진을 1~32개 선택하세요.',
  photo_format: '한 장으로 된 JPG·JPEG·PNG 파일을 선택하세요.',
  photo_invalid: '손상되었거나 읽을 수 없는 JPG·PNG 사진입니다.',
  photo_limit: '사진 입력 크기, 픽셀 수 또는 PDF 출력 한도를 초과했습니다.',
  stitch_count: '사진을 2~32장 선택하세요.',
  stitch_format: '확장자와 실제 형식이 일치하는 JPG·JPEG·PNG 사진을 선택하세요.',
  stitch_frames: '여러 프레임이 있는 사진은 이어 붙일 수 없습니다.',
  stitch_invalid: '손상되었거나 읽을 수 없는 사진입니다.',
  stitch_path: '올바른 사진 파일과 저장 위치를 선택하세요.',
  stitch_options: '방향, 정렬, 배경, 저장 형식과 0~256 px 사이의 정수 여백을 확인하세요.',
  stitch_output: '선택한 저장 형식과 같은 확장자를 사용하세요.',
  stitch_limit: '입력 또는 결과 크기 한도를 초과했습니다. 사진 수나 크기, 여백을 줄이세요.',
  stitch_verify: '이어 붙인 사진을 검증하지 못했습니다.',
  stitch_dependency: '이미지 처리 구성 요소를 불러올 수 없습니다.',
  target_value: '0보다 크고 32 MB 이하인 목표 용량을 입력하세요. 소수점 아래 세 자리까지 입력할 수 있습니다.',
  target_options: 'JPEG 또는 WebP 저장 형식과 축소 옵션을 확인하세요.',
  target_path: '입력 이미지와 저장 위치를 확인하세요.',
  target_format: '확장자와 실제 형식이 일치하는 JPG·PNG·WebP 이미지를 선택하세요.',
  target_frames: '여러 프레임이 있는 이미지는 처리할 수 없습니다.',
  target_invalid: '손상되었거나 읽을 수 없는 이미지입니다.',
  target_limit: '입력 파일 크기나 픽셀 한도를 초과했거나 메모리가 부족합니다.',
  target_output: '선택한 JPEG 또는 WebP 형식과 일치하는 확장자를 사용하세요.',
  target_unmet_fixed: '현재 해상도에서 최소 품질까지 시도했지만 목표 용량을 맞추지 못했습니다. 결과를 저장하지 않았습니다.',
  target_unmet: '허용한 품질과 해상도 안에서 목표 용량을 맞추지 못했습니다. 결과를 저장하지 않았습니다.',
  target_dependency: '선택한 이미지 형식을 처리할 구성 요소를 사용할 수 없습니다.',
  target_encode: '이미지를 다시 인코딩하지 못했습니다.',
  target_verify: '저장할 이미지의 크기, 내용 또는 용량을 검증하지 못했습니다.',
  privacy_count: 'JPEG·WebP 사진을 1~32장 선택하세요.',
  privacy_path: '입력 사진과 저장 폴더를 확인하세요.',
  privacy_format: '확장자와 실제 형식이 일치하는 JPEG·WebP 사진을 선택하세요.',
  privacy_frames: '여러 프레임이 있는 사진은 처리할 수 없습니다.',
  privacy_invalid: '손상되었거나 읽을 수 없는 사진입니다.',
  privacy_limit: '입력 사진 또는 결과 크기가 처리 한도를 초과했습니다.',
  privacy_icc: '선택한 ICC 보존 정책을 검증하지 못했습니다.',
  privacy_verify: '메타데이터 제거 결과 또는 사진 구조를 검증하지 못했습니다.',
  privacy_dependency: '선택한 이미지 형식을 처리할 구성 요소를 사용할 수 없습니다.',
  privacy_name: '같은 결과 파일명이 있습니다. 파일을 나누어 처리하세요.',
  rotate_count: 'JPG·PNG·WebP 사진을 1~32장 선택하세요.',
  rotate_path: '입력 사진과 사본 저장 폴더를 확인하세요.',
  rotate_format: '확장자와 실제 형식이 일치하는 JPG·PNG·WebP 사진을 선택하세요.',
  rotate_frames: '여러 프레임이 있는 사진은 회전할 수 없습니다.',
  rotate_invalid: '손상되었거나 읽을 수 없는 사진입니다.',
  rotate_limit: '입력 사진 또는 결과가 처리 한도를 초과했습니다.',
  rotate_dependency: '선택한 이미지 형식을 처리할 구성 요소를 사용할 수 없습니다.',
  rotate_name: '같은 결과 파일명이 있습니다. 파일을 나누어 처리하세요.',
  rotate_icc: '선택한 ICC 보존 정책을 검증하지 못했습니다.',
  rotate_verify: '회전 방향, 크기 또는 저장된 이미지 데이터를 검증하지 못했습니다.',
  crop_ratio: '가로·세로 비율을 1~16,000 사이의 정수로 입력하세요.',
  crop_anchor: '자르기 기준 위치를 선택하세요.',
  crop_bounds: '이 비율은 사진에서 한 픽셀 이상의 자르기 영역을 만들 수 없습니다.',
  crop_frames: '여러 프레임이 있는 사진은 자를 수 없습니다.',
  crop_verify: '자르기 위치, 치수 또는 저장된 이미지 데이터를 검증하지 못했습니다.',
  watermark_options: '워터마크의 위치, 크기, 불투명도, 여백 또는 색상을 확인하세요.',
  watermark_text: '워터마크 문자를 한 줄로 1~80자 입력하세요.',
  watermark_font: '워터마크에 사용할 Windows 글꼴을 불러오지 못했습니다.',
  watermark_glyph: '사용 가능한 Windows 글꼴이 입력한 문자를 모두 지원하지 않습니다.',
  watermark_logo: 'PNG 로고 파일을 선택하세요.',
  watermark_frames: '여러 프레임이 있는 사진이나 로고는 사용할 수 없습니다.',
  watermark_empty: '현재 설정에서 보이는 워터마크가 없습니다.',
  watermark_bounds: '워터마크가 사진에 들어가지 않습니다. 크기, 여백 또는 문자를 조절하세요.',
  watermark_depth: '픽셀 정밀도 보존을 위해 16비트 이상 이미지는 워터마크를 적용할 수 없습니다.',
  watermark_profile: 'RGB 워터마크 사본에 원본 색상 프로파일을 유지할 수 없습니다. ICC 보존 설정을 확인하세요.',
  watermark_verify: '워터마크의 위치, 합성 픽셀 또는 저장 결과를 검증하지 못했습니다.',
};

function pdfMergeStatus(text) {
  document.getElementById('pdf-status').textContent = text;
}

function pdfMergeError(code, file) {
  if (code === 'path') {
    const card = document.getElementById('pdf-job-controls').parentElement.id;
    if (card === 'stitch-card') code = 'stitch_path';
    if (card === 'target-card') code = 'target_path';
    if (card === 'privacy-card') code = 'privacy_path';
    if (card === 'text-encoding-card') code = 'encoding_path';
    if (['photo-rotate-card', 'photo-crop-card', 'photo-watermark-card'].includes(card)) code = 'rotate_path';
  }
  const sharedImageError = /^(?:crop|watermark)_(count|format|invalid|limit|dependency|name|icc)$/.exec(code);
  if (sharedImageError) code = 'rotate_' + sharedImageError[1];
  const message = uiText('pdf_err_' + code, pdfMergeErrors[code] || pdfMergeErrors.io);
  pdfMergeStatus(file ? file + ' · ' + message : message);
}

function renderPdfOrderedInputs(prefix, inputs, minimum, changed, ordered = true) {
  const output = document.getElementById(prefix + '-output');
  const list = document.getElementById(prefix + '-inputs');
  const add = document.getElementById(prefix + '-add');
  list.replaceChildren();
  inputs.forEach((path, index) => {
    const item = document.createElement('li');
    const row = document.createElement('div');
    row.className = 'pdf-merge-row';
    const name = document.createElement('span');
    name.className = 'pdf-merge-path';
    name.textContent = path;
    row.append(name);
    const controls = [
      ['pdf_up', '위로', index - 1, index === 0],
      ['pdf_down', '아래로', index + 1, index === inputs.length - 1],
      ['pdf_remove', '제거', -1, false],
    ];
    for (const [key, label, to, disabled] of (ordered ? controls : controls.slice(-1))) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn btn-outline';
      button.textContent = uiText(key, label);
      button.setAttribute('aria-label', button.textContent + ' · ' + path.split(/[\\/]/).at(-1));
      button.disabled = pdfMergeBusy || disabled;
      button.onclick = () => {
        inputs.splice(index, 1);
        if (to >= 0) inputs.splice(to, 0, path);
        if (changed) changed();
        pdfMergeStatus('');
        renderPdfMergeInputs();
        const itemIndex = to < 0 ? Math.min(index, inputs.length - 1) : to;
        const next = list.children[itemIndex];
        (next?.querySelector('button:not([disabled])') || add).focus();
      };
      row.append(button);
    }
    item.append(row);
    list.append(item);
  });
  add.disabled = pdfMergeBusy;
  document.getElementById(prefix + '-save').disabled = pdfMergeBusy;
  document.getElementById(prefix + '-start').disabled =
    pdfMergeBusy || inputs.length < minimum || !output.value;
}

function renderPdfMergeInputs() {
  renderPdfOrderedInputs('pdf', pdfMergeInputs, 2);
  renderPdfOrderedInputs('pdf-photo', pdfPhotoInputs, 1);
  document.getElementById('pdf-cancel').hidden = !pdfMergeJob;
  renderPdfRotationControls();
  renderPdfSplitControls();
  renderPdfImageControls();
  renderPdfEditControls();
  renderPdfOrderControls();
  renderPdfCompressionControls();
  renderPdfPasswordControls();
  renderPdfTextControls();
  renderTextEncodingControls();
  renderFileHealthControls();
  renderStitchControls();
  renderTargetControls();
  renderPdfOrderedInputs('privacy', privacyInputs, 1, resetPrivacyResult, false);
  document.getElementById('privacy-keep-icc').disabled = pdfMergeBusy;
  renderPhotoRotationControls();
  renderPhotoCropControls();
  renderPhotoWatermarkControls();
}

function renderPdfRotationControls() {
  const scope = document.getElementById('pdf-rotate-scope').value;
  document.getElementById('pdf-rotate-range').hidden = scope !== 'selected';
  for (const field of ['open', 'save', 'scope', 'pages', 'angle']) {
    document.getElementById('pdf-rotate-' + field).disabled = pdfMergeBusy;
  }
  document.getElementById('pdf-rotate-start').disabled = pdfMergeBusy ||
    !document.getElementById('pdf-rotate-source').value ||
    !document.getElementById('pdf-rotate-output').value;
}

function showPdfJobControls(card) {
  const controls = document.getElementById('pdf-job-controls');
  if (controls.parentElement.id !== card) document.getElementById(card).append(controls);
  const labels = {
    'stitch-card': ['stitch_progress', '사진 이어 붙이기 진행률'],
    'target-card': ['target_progress', '목표 용량 작업 진행률'],
    'privacy-card': ['privacy_progress', '메타데이터 제거 진행률'],
    'photo-rotate-card': ['photo_rotate_progress', '사진 일괄 회전 진행률'],
    'photo-crop-card': ['photo_crop_progress', '사진 일괄 자르기 진행률'],
    'photo-watermark-card': ['photo_watermark_progress', '사진 일괄 워터마크 진행률'],
  };
  document.getElementById('pdf-progress').setAttribute('aria-label',
    uiText(...(labels[card] || ['pdf_progress_label', 'PDF 작업 진행률'])));
}

async function choosePdfMergePaths(save, photos = false) {
  if (pdfMergeBusy) return;
  const inputs = photos ? pdfPhotoInputs : pdfMergeInputs;
  showPdfJobControls(photos ? 'pdf-photo-card' : 'pdf-merge-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = photos
      ? await pywebview.api.choose_pdf_paths(save, false, false, '', true)
      : await pywebview.api.choose_pdf_paths(save);
    if (save && result.path) {
      document.getElementById(photos ? 'pdf-photo-output' : 'pdf-output').value = result.path;
    } else if (!save && result.paths?.length) {
      const known = new Set(inputs.map(path => path.toLowerCase()));
      const incoming = result.paths.filter(path => {
        const key = path.toLowerCase();
        if (known.has(key)) return false;
        known.add(key);
        return true;
      });
      if (photos && incoming.length !== result.paths.length) {
        pdfMergeError('same');
        return;
      }
      if (inputs.length + incoming.length > 32) {
        pdfMergeError(photos ? 'photo_count' : 'count');
        return;
      }
      inputs.push(...incoming);
    }
    pdfMergeStatus('');
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

async function choosePdfRotationPath(save) {
  if (pdfMergeBusy) return;
  showPdfJobControls('pdf-rotate-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = await pywebview.api.choose_pdf_paths(save, true);
    if (result.path) {
      document.getElementById(save ? 'pdf-rotate-output' : 'pdf-rotate-source').value = result.path;
      pdfMergeStatus('');
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function startPdfMerge() {
  const destination = document.getElementById('pdf-output').value;
  return runPdfJob('pdf-merge-card', pdfMergeInputs.length,
    () => pywebview.api.start_pdf_merge([...pdfMergeInputs], destination));
}

function startPdfPhotos() {
  const destination = document.getElementById('pdf-photo-output').value;
  return runPdfJob('pdf-photo-card', pdfPhotoInputs.length,
    () => pywebview.api.start_photos_to_pdf([...pdfPhotoInputs], destination));
}

function startPdfRotation() {
  const source = document.getElementById('pdf-rotate-source').value;
  const destination = document.getElementById('pdf-rotate-output').value;
  const angle = Number(document.getElementById('pdf-rotate-angle').value);
  const selection = document.getElementById('pdf-rotate-scope').value === 'all'
    ? null : document.getElementById('pdf-rotate-pages').value;
  return runPdfJob('pdf-rotate-card', 1,
    () => pywebview.api.start_pdf_rotation(source, destination, angle, selection));
}

function renderPdfSplitControls() {
  document.getElementById('pdf-split-range').hidden =
    document.getElementById('pdf-split-mode').value !== 'ranges';
  for (const field of ['open', 'save', 'mode', 'ranges']) {
    document.getElementById('pdf-split-' + field).disabled = pdfMergeBusy;
  }
  document.getElementById('pdf-split-preview').disabled = pdfMergeBusy ||
    !document.getElementById('pdf-split-source').value ||
    !document.getElementById('pdf-split-folder').value;
  document.getElementById('pdf-split-start').disabled = pdfMergeBusy || !pdfSplitPreview;
}

function renderPdfSplitRows(id, rows) {
  const list = document.getElementById(id);
  list.replaceChildren();
  for (const row of rows) {
    const item = document.createElement('li');
    const range = row.first === row.last ? String(row.first) : row.first + '–' + row.last;
    item.textContent = uiText('pdf_split_row', '{name} · {range}쪽', { name: row.name, range });
    list.append(item);
  }
  list.hidden = rows.length === 0;
}

function resetPdfSplitPreview() {
  pdfSplitPreview = null;
  renderPdfSplitRows('pdf-split-outputs', []);
  renderPdfSplitRows('pdf-split-pending', []);
  for (const field of ['count', 'result', 'temp']) {
    document.getElementById('pdf-split-' + field).textContent = '';
  }
  if (document.getElementById('pdf-job-controls').parentElement.id === 'pdf-split-card') pdfMergeStatus('');
  renderPdfSplitControls();
}

async function choosePdfSplitPath(folder) {
  if (pdfMergeBusy) return;
  showPdfJobControls('pdf-split-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = await pywebview.api.choose_pdf_paths(folder, false, true);
    if (result.path) {
      document.getElementById(folder ? 'pdf-split-folder' : 'pdf-split-source').value = result.path;
      resetPdfSplitPreview();
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function previewPdfSplit() {
  if (pdfMergeBusy) return;
  const source = document.getElementById('pdf-split-source').value;
  const folder = document.getElementById('pdf-split-folder').value;
  const selection = document.getElementById('pdf-split-mode').value === 'pages'
    ? null : document.getElementById('pdf-split-ranges').value;
  resetPdfSplitPreview();
  return runPdfJob('pdf-split-card', 1,
    () => pywebview.api.preview_pdf_split(source, folder, selection), 'preview');
}

function startPdfSplit() {
  if (pdfMergeBusy || !pdfSplitPreview) return;
  const { id, total } = pdfSplitPreview;
  return runPdfJob('pdf-split-card', total, () => pywebview.api.start_pdf_split(id), 'split');
}

function showPdfSplitResult(result) {
  const outcome = {
    done: ['pdf_split_done', '나누기를 완료했습니다.'],
    cancelled: ['pdf_split_cancelled', '나누기를 중단했습니다.'],
    failed: ['pdf_split_failed', '나누기 중 오류가 발생했습니다.'],
  }[result.status];
  const counts = uiText('pdf_split_totals', '저장 {completed}개 · 미완료 {pending}개',
    { completed: result.completed, pending: result.pending.length });
  document.getElementById('pdf-split-result').textContent = uiText(...outcome) + ' ' + counts;
  renderPdfSplitRows('pdf-split-pending', result.pending);
  document.getElementById('pdf-split-temp').textContent = pdfTemporaryMessage(result.temporary);
}

function pdfTemporaryMessage(temporary) {
  const lines = {
    none: ['pdf_split_temp_none', '남은 임시 파일이 없습니다.'],
    retained: ['pdf_split_temp_retained', '임시 파일이 남아 있습니다. {path}'],
    unknown: ['pdf_split_temp_unknown', '임시 파일 정리 여부를 확인할 수 없습니다. {path}'],
  };
  const [key, fallback] = lines[temporary.state];
  return uiText(key, fallback, { path: temporary.path });
}

function renderPdfImageControls() {
  const field = name => document.getElementById('pdf-render-' + name);
  const ranges = field('mode').value === 'ranges';
  field('range').hidden = !ranges;
  for (const name of ['open', 'save', 'mode', 'ranges', 'format', 'scale']) field(name).disabled = pdfMergeBusy;
  field('preview').disabled = pdfMergeBusy || !field('source').value || !field('folder').value ||
    (ranges && !field('ranges').value.trim());
  field('start').disabled = pdfMergeBusy || !pdfRenderPreview;
}

function renderPdfImageRows(id, rows) {
  const list = document.getElementById('pdf-render-' + id);
  list.replaceChildren(...rows.map(row => {
    const item = document.createElement('li');
    item.textContent = uiText(row.estimated ? 'pdf_render_row_estimate' : 'pdf_render_row_actual', row.estimated
      ? '{page}쪽 · {name} · 예상 {width} × {height} px' : '{page}쪽 · {name} · 실제 {width} × {height} px', row);
    return item;
  }));
  list.hidden = !rows.length;
}

function resetPdfImagePreview() {
  pdfRenderPreview = null;
  for (const list of ['outputs', 'saved', 'pending']) renderPdfImageRows(list, []);
  for (const name of ['review', 'result']) document.getElementById('pdf-render-' + name).hidden = true;
  if (document.getElementById('pdf-job-controls').parentElement.id === 'pdf-render-card') pdfMergeStatus('');
  renderPdfImageControls();
}

async function choosePdfImagePath(folder) {
  if (pdfMergeBusy) return;
  showPdfJobControls('pdf-render-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = await pywebview.api.choose_pdf_paths(folder, false, false, 'render');
    if (result.path) {
      document.getElementById(folder ? 'pdf-render-folder' : 'pdf-render-source').value = result.path;
      resetPdfImagePreview();
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function previewPdfImages() {
  if (pdfMergeBusy) return;
  const value = name => document.getElementById('pdf-render-' + name).value;
  resetPdfImagePreview();
  return runPdfJob('pdf-render-card', 1, () => pywebview.api.preview_pdf_images(
    value('source'), value('folder'), value('mode') === 'all' ? null : value('ranges'),
    value('format'), Number(value('scale'))), 'render');
}

function startPdfImages() {
  if (pdfMergeBusy || !pdfRenderPreview) return;
  const { id, total } = pdfRenderPreview;
  pdfRenderPreview = null;
  return runPdfJob('pdf-render-card', total, () => pywebview.api.start_pdf_images(id), 'render');
}

function showPdfImageResult(result) {
  const label = { done: ['pdf_render_done', '이미지 사본을 저장했습니다.'],
    cancelled: ['pdf_render_cancelled', '이미지 변환을 취소했습니다. 완료 파일은 유지됩니다.'],
    failed: ['pdf_render_failed', '이미지 변환이 중단되었습니다.'] }[result.status];
  const counts = uiText('pdf_split_totals', '저장 {completed}개 · 미완료 {pending}개',
    { completed: result.completed, pending: result.pending.length });
  document.getElementById('pdf-render-summary').textContent = uiText(...label) + ' ' + counts;
  renderPdfImageRows('saved', result.saved);
  renderPdfImageRows('pending', result.pending);
  document.getElementById('pdf-render-saved-label').hidden = !result.saved.length;
  document.getElementById('pdf-render-pending-label').hidden = !result.pending.length;
  document.getElementById('pdf-render-temporary').textContent = pdfTemporaryMessage(result.temporary);
  document.getElementById('pdf-render-result').hidden = false;
}

function renderPdfEditControls() {
  const removing = document.getElementById('pdf-edit-mode').value === 'delete';
  document.getElementById('pdf-edit-range-label').textContent = removing
    ? uiText('pdf_edit_delete_pages', '삭제할 페이지 (사본에서 제외)')
    : uiText('pdf_edit_extract_pages', '추출할 페이지');
  const start = document.getElementById('pdf-edit-start');
  start.textContent = removing
    ? uiText('pdf_edit_save_delete', '삭제 반영 사본 저장')
    : uiText('pdf_edit_save_extract', '추출 사본 저장');
  start.disabled = pdfMergeBusy || !pdfEditPreview;
  for (const field of ['open', 'save', 'mode', 'selection']) {
    document.getElementById('pdf-edit-' + field).disabled = pdfMergeBusy;
  }
  document.getElementById('pdf-edit-preview-button').disabled = pdfMergeBusy ||
    !document.getElementById('pdf-edit-source').value ||
    !document.getElementById('pdf-edit-output').value;
}

function resetPdfEditPreview() {
  pdfEditPreview = null;
  document.getElementById('pdf-edit-review').hidden = true;
  if (document.getElementById('pdf-job-controls').parentElement.id === 'pdf-edit-card') pdfMergeStatus('');
  renderPdfEditControls();
}

async function choosePdfEditPath(save) {
  if (pdfMergeBusy) return;
  showPdfJobControls('pdf-edit-card');
  const operation = document.getElementById('pdf-edit-mode').value;
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = await pywebview.api.choose_pdf_paths(save, false, false, operation);
    if (result.path) {
      document.getElementById(save ? 'pdf-edit-output' : 'pdf-edit-source').value = result.path;
      resetPdfEditPreview();
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function compactPdfPages(pages) {
  const ranges = [];
  for (let index = 0; index < pages.length; index++) {
    const first = pages[index];
    while (pages[index + 1] === pages[index] + 1) index++;
    const last = pages[index];
    ranges.push(first === last ? String(first) : first + '–' + last);
  }
  return ranges.join(', ');
}

function showPdfEditPreview(result) {
  const selected = compactPdfPages(result.selected);
  document.getElementById('pdf-edit-review-selected').textContent = result.operation === 'delete'
    ? uiText('pdf_edit_review_delete', '삭제할 페이지 (사본에서 제외) · {range}', { range: selected })
    : uiText('pdf_edit_review_extract', '추출할 페이지 · {range}', { range: selected });
  document.getElementById('pdf-edit-review-saved').textContent =
    uiText('pdf_edit_review_saved', '실제로 저장할 원본 페이지 · {range} ({count}쪽)',
      { range: compactPdfPages(result.saved), count: result.pages });
  document.getElementById('pdf-edit-review-file').textContent =
    uiText('pdf_edit_review_file', '결과 파일명 · {name}', { name: result.name });
  document.getElementById('pdf-edit-review').hidden = false;
}

function previewPdfPageEdit() {
  if (pdfMergeBusy) return;
  const source = document.getElementById('pdf-edit-source').value;
  const destination = document.getElementById('pdf-edit-output').value;
  const operation = document.getElementById('pdf-edit-mode').value;
  const selection = document.getElementById('pdf-edit-selection').value;
  resetPdfEditPreview();
  return runPdfJob('pdf-edit-card', 1,
    () => pywebview.api.preview_pdf_page_edit(source, destination, operation, selection), 'edit');
}

function startPdfPageEdit() {
  if (pdfMergeBusy || !pdfEditPreview) return;
  const id = pdfEditPreview;
  return runPdfJob('pdf-edit-card', 1, () => pywebview.api.start_pdf_page_edit(id), 'edit-save');
}

function renderPdfOrderControls() {
  const field = name => document.getElementById('pdf-reorder-' + name);
  const index = field('pages').selectedIndex;
  field('open').disabled = field('save').disabled = pdfMergeBusy;
  field('inspect').disabled = pdfMergeBusy || !field('source').value;
  field('pages').disabled = pdfMergeBusy || !pdfOrderSourceId;
  field('up').disabled = pdfMergeBusy || index <= 0;
  field('down').disabled = pdfMergeBusy || index < 0 || index >= pdfOrderPages.length - 1;
  field('restore').disabled = pdfMergeBusy || pdfOrderPages.every((number, position) => number === position + 1);
  field('preview').disabled = pdfMergeBusy || !pdfOrderSourceId || !field('output').value;
  field('start').disabled = pdfMergeBusy || !pdfOrderPreview;
}

function resetPdfOrderPreview() {
  pdfOrderPreview = '';
  document.getElementById('pdf-reorder-review').hidden = true;
  renderPdfOrderControls();
}

function showPdfOrderPages(index = 0) {
  const pages = document.getElementById('pdf-reorder-pages');
  pages.replaceChildren(...pdfOrderPages.map(number => new Option(
    uiText('pdf_reorder_page', '원본 {number}쪽', { number }), String(number))));
  pages.selectedIndex = pdfOrderPages.length ? index : -1;
  resetPdfOrderPreview();
}

function resetPdfOrderSource() {
  pdfOrderSourceId = '';
  pdfOrderPages = [];
  showPdfOrderPages();
}

function movePdfPage(offset) {
  const list = document.getElementById('pdf-reorder-pages');
  const index = list.selectedIndex;
  const next = index + offset;
  if (pdfMergeBusy || index < 0 || next < 0 || next >= pdfOrderPages.length) return;
  [pdfOrderPages[index], pdfOrderPages[next]] = [pdfOrderPages[next], pdfOrderPages[index]];
  showPdfOrderPages(next);
  list.focus();
}

function restorePdfOrder() {
  if (pdfMergeBusy) return;
  pdfOrderPages = Array.from({ length: pdfOrderPages.length }, (_, index) => index + 1);
  showPdfOrderPages();
}

async function choosePdfOrderPath(save) {
  if (pdfMergeBusy) return;
  showPdfJobControls('pdf-reorder-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  let inspect = false;
  try {
    const result = await pywebview.api.choose_pdf_paths(save, false, false, 'reorder');
    if (result.path) {
      document.getElementById(save ? 'pdf-reorder-output' : 'pdf-reorder-source').value = result.path;
      if (save) resetPdfOrderPreview();
      else inspect = true;
      pdfMergeStatus('');
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
  if (inspect) return inspectPdfOrder();
}

function inspectPdfOrder() {
  if (pdfMergeBusy) return;
  const source = document.getElementById('pdf-reorder-source').value;
  resetPdfOrderSource();
  return runPdfJob('pdf-reorder-card', 1, () => pywebview.api.inspect_pdf_page_order(source), 'order-source');
}

function previewPdfOrder() {
  if (pdfMergeBusy || !pdfOrderSourceId) return;
  const output = document.getElementById('pdf-reorder-output').value;
  resetPdfOrderPreview();
  return runPdfJob('pdf-reorder-card', 1,
    () => pywebview.api.preview_pdf_page_order(pdfOrderSourceId, output, pdfOrderPages), 'order');
}

function startPdfOrder() {
  if (pdfMergeBusy || !pdfOrderPreview) return;
  const id = pdfOrderPreview;
  resetPdfOrderPreview();
  return runPdfJob('pdf-reorder-card', 1, () => pywebview.api.start_pdf_page_order(id));
}

function renderPdfCompressionControls() {
  const field = name => document.getElementById('pdf-compress-' + name);
  field('open').disabled = field('save').disabled = pdfMergeBusy;
  field('start').disabled = pdfMergeBusy || !field('source').value || !field('output').value;
}

function resetPdfCompressionResult() {
  for (const name of ['sizes', 'temporary']) document.getElementById('pdf-compress-' + name).textContent = '';
  document.getElementById('pdf-compress-result').hidden = true;
}

async function choosePdfCompressionPath(save) {
  if (pdfMergeBusy) return;
  showPdfJobControls('pdf-compress-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = await pywebview.api.choose_pdf_paths(save, false, false, 'compress');
    if (result.path) {
      document.getElementById(save ? 'pdf-compress-output' : 'pdf-compress-source').value = result.path;
      resetPdfCompressionResult();
      pdfMergeStatus('');
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function startPdfCompression() {
  if (pdfMergeBusy) return;
  const source = document.getElementById('pdf-compress-source').value;
  const output = document.getElementById('pdf-compress-output').value;
  resetPdfCompressionResult();
  return runPdfJob('pdf-compress-card', 1, () => pywebview.api.start_pdf_compression(source, output), 'compress');
}

function showPdfCompressionResult(result) {
  document.getElementById('pdf-compress-sizes').textContent = 'result_bytes' in result
    ? uiText('pdf_compress_sizes', '원본 {original} B · 결과 {resultBytes} B · 감소량 {reduction} B ({percent}%)', {
      original: result.original.toLocaleString(), resultBytes: result.result_bytes.toLocaleString(),
      reduction: result.reduction.toLocaleString(), percent: result.percent.toLocaleString(),
    })
    : uiText('pdf_compress_original', '원본 {original} B', { original: result.original.toLocaleString() });
  document.getElementById('pdf-compress-temporary').textContent = pdfTemporaryMessage(result.temporary);
  document.getElementById('pdf-compress-result').hidden = false;
  if (result.status === 'done') {
    pdfMergeStatus(uiText('pdf_compress_done', '용량을 줄인 사본을 저장했습니다. {path}', result));
  } else if (result.status === 'no_gain') {
    pdfMergeStatus(uiText('pdf_compress_no_gain', '용량이 줄지 않아 사본을 저장하지 않았습니다.'));
  } else if (result.status === 'cancelled') {
    pdfMergeStatus(uiText('pdf_cancelled', 'PDF 작업을 취소했습니다. 결과 파일을 저장하지 않았습니다.'));
  } else {
    pdfMergeError(result.error, result.file);
  }
}

function pdfPasswordField(name) {
  return document.getElementById('pdf-password-' + name);
}

function clearPdfPasswordFields() {
  pdfPasswordField('secret').value = '';
  pdfPasswordField('confirm').value = '';
  pdfPasswordField('authorized').checked = false;
}

function resetPdfPassword() {
  clearPdfPasswordFields();
  pdfPasswordField('temporary').textContent = '';
  if (document.getElementById('pdf-job-controls').parentElement.id === 'pdf-password-card') pdfMergeStatus('');
}

window.addEventListener('pagehide', clearPdfPasswordFields);

function renderPdfPasswordControls() {
  const removing = pdfPasswordField('mode').value === 'remove';
  pdfPasswordField('confirm-row').hidden = removing;
  pdfPasswordField('remove-note').hidden = !removing;
  for (const field of ['open', 'save', 'mode', 'secret', 'confirm', 'authorized']) {
    pdfPasswordField(field).disabled = pdfMergeBusy;
  }
  pdfPasswordField('start').disabled = pdfMergeBusy || !pdfPasswordField('source').value ||
    !pdfPasswordField('output').value;
}

async function choosePdfPasswordPath(save) {
  if (pdfMergeBusy) return;
  showPdfJobControls('pdf-password-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = await pywebview.api.choose_pdf_paths(save, false, false, 'password-' + pdfPasswordField('mode').value);
    if (result.path) {
      pdfPasswordField(save ? 'output' : 'source').value = result.path;
      resetPdfPassword();
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function startPdfPassword() {
  if (pdfMergeBusy) return;
  pdfPasswordField('temporary').textContent = '';
  return runPdfJob('pdf-password-card', 1, () => {
    try {
      return pywebview.api.start_pdf_password(pdfPasswordField('source').value, pdfPasswordField('output').value,
        pdfPasswordField('mode').value, pdfPasswordField('secret').value, pdfPasswordField('confirm').value,
        pdfPasswordField('authorized').checked);
    } finally {
      clearPdfPasswordFields();
    }
  }, 'password');
}

let pdfTextPreview = '';

function pdfTextField(name) {
  return document.getElementById('pdf-text-' + name);
}

function renderPdfTextControls() {
  pdfTextField('range').hidden = pdfTextField('mode').value !== 'ranges';
  for (const name of ['open', 'mode', 'ranges']) pdfTextField(name).disabled = pdfMergeBusy;
  pdfTextField('preview').disabled = pdfMergeBusy || !pdfTextField('source').value;
  pdfTextField('copy').disabled = pdfTextField('save').disabled = pdfMergeBusy || !pdfTextPreview;
}

function resetPdfText() {
  const previous = pdfTextPreview;
  pdfTextPreview = '';
  pdfTextField('review').hidden = true;
  pdfTextField('pages').replaceChildren();
  pdfTextField('temporary').textContent = '';
  if (previous) pywebview.api.clear_pdf_text(previous).catch(() => {});
  if (document.getElementById('pdf-job-controls').parentElement.id === 'pdf-text-card') pdfMergeStatus('');
  renderPdfTextControls();
}

async function choosePdfTextSource() {
  if (pdfMergeBusy) return;
  showPdfJobControls('pdf-text-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = await pywebview.api.choose_pdf_paths(false, false, false, 'text');
    if (result.path) {
      pdfTextField('source').value = result.path;
      resetPdfText();
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function previewPdfText() {
  if (pdfMergeBusy) return;
  resetPdfText();
  const selection = pdfTextField('mode').value === 'ranges' ? pdfTextField('ranges').value : null;
  return runPdfJob('pdf-text-card', 1, () => pywebview.api.preview_pdf_text(pdfTextField('source').value, selection), 'text');
}

function showPdfTextReview(result) {
  const statuses = {
    text: ['pdf_text_found', '텍스트 있음'],
    scan: ['pdf_text_scan', '이미지 있음 · 기존 텍스트 없음 (스캔 가능성)'],
    empty: ['pdf_text_empty', '텍스트 미검출'],
    mapping: ['pdf_text_mapping', '글꼴 매핑을 확인할 수 없어 제외됨'],
  };
  const skipped = result.text_pages.filter(page => page.status !== 'text').length;
  pdfTextField('summary').textContent = uiText('pdf_text_summary',
    '선택 {pages}쪽 · 추출 {characters}자 · 복사/저장 제외 {skipped}쪽 · UTF-8 {bytes} B',
    { pages: result.text_pages.length, characters: result.characters, skipped, bytes: result.output_bytes });
  pdfTextField('pages').replaceChildren(...result.text_pages.map(page => {
    const row = document.createElement('li');
    const detail = document.createElement('details');
    const header = document.createElement('summary');
    header.textContent = uiText('pdf_text_row', '{page}쪽 · {state} · {characters}자', {
      page: page.page, state: uiText(...statuses[page.status]), characters: page.characters,
    });
    detail.append(header);
    if (page.preview) {
      const text = document.createElement('pre');
      text.style.whiteSpace = 'pre-wrap';
      text.style.overflowWrap = 'anywhere';
      text.textContent = page.preview;
      detail.append(text);
    }
    if (page.omitted) {
      const note = document.createElement('p');
      note.textContent = uiText('pdf_text_omitted', '이 페이지의 끝 {count}자는 미리보기에서 생략됩니다.', { count: page.omitted });
      detail.append(note);
    }
    detail.open = Boolean(page.preview);
    row.append(detail);
    return row;
  }));
  pdfTextField('review').hidden = false;
}

async function copyPdfText() {
  if (pdfMergeBusy || !pdfTextPreview) return;
  showPdfJobControls('pdf-text-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = await pywebview.api.copy_pdf_text(pdfTextPreview);
    if (result.error) pdfMergeError(result.error);
    else pdfMergeStatus(uiText('pdf_text_copied', '추출한 {characters}자를 복사했습니다.', result));
  } catch {
    pdfMergeError('text_clipboard');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

async function savePdfText() {
  if (pdfMergeBusy || !pdfTextPreview) return;
  const id = pdfTextPreview;
  showPdfJobControls('pdf-text-card');
  pdfTextField('temporary').textContent = '';
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  let destination = '';
  try {
    const result = await pywebview.api.choose_pdf_paths(true, false, false, 'text');
    destination = result.path;
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
  if (destination && id === pdfTextPreview) {
    return runPdfJob('pdf-text-card', 1, () => pywebview.api.start_pdf_text_save(id, destination), 'text-save');
  }
}

let textEncodingPreview = '';

function textEncodingField(name) {
  return document.getElementById('text-encoding-' + name);
}

function renderTextEncodingControls() {
  for (const name of ['open', 'from', 'to']) textEncodingField(name).disabled = pdfMergeBusy;
  textEncodingField('preview').disabled = pdfMergeBusy || !textEncodingField('source').value;
  textEncodingField('save').disabled = pdfMergeBusy || !textEncodingPreview;
}

function resetTextEncoding() {
  const previous = textEncodingPreview;
  textEncodingPreview = '';
  textEncodingField('review').hidden = true;
  textEncodingField('content').textContent = '';
  textEncodingField('temporary').textContent = '';
  if (previous) pywebview.api.clear_text_encoding(previous).catch(() => {});
  if (document.getElementById('pdf-job-controls').parentElement.id === 'text-encoding-card') pdfMergeStatus('');
  renderTextEncodingControls();
}

async function chooseTextEncodingSource() {
  if (pdfMergeBusy) return;
  showPdfJobControls('text-encoding-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const result = await pywebview.api.choose_text_encoding_path();
    if (result.error) pdfMergeError(result.error);
    if (result.path) {
      textEncodingField('source').value = result.path;
      resetTextEncoding();
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function previewTextEncoding() {
  if (pdfMergeBusy) return;
  resetTextEncoding();
  return runPdfJob('text-encoding-card', 1, () => pywebview.api.preview_text_encoding(
    textEncodingField('source').value, textEncodingField('from').value, textEncodingField('to').value), 'encoding');
}

function showTextEncodingReview(result) {
  const names = {'utf-8': 'UTF-8', 'utf-8-sig': 'UTF-8', cp949: 'CP949', 'euc-kr': 'EUC-KR',
    'utf-16-le': 'UTF-16 LE', 'utf-16-be': 'UTF-16 BE'};
  const bomLabel = present => present ? uiText('encoding_bom_yes', 'BOM 있음') : uiText('encoding_bom_no', 'BOM 없음');
  textEncodingField('summary').textContent = uiText('encoding_summary',
    '{source} ({sourceBom}) → {target} ({targetBom}) · {characters}자 · {input} → {output} B',
    { source: names[result.source_encoding], target: names[result.target_encoding],
      sourceBom: bomLabel(result.source_bom), targetBom: bomLabel(result.target_bom),
      characters: result.characters, input: result.input_bytes, output: result.output_bytes });
  textEncodingField('newlines').textContent = uiText('encoding_newlines',
    '보존할 줄바꿈 · CRLF {crlf} · LF {lf} · CR {cr}', result);
  textEncodingField('content').textContent = result.preview;
  textEncodingField('omitted').textContent = result.omitted
    ? uiText('encoding_omitted', '미리보기에서 뒤 {omitted}자를 생략합니다. 사본에는 전체 텍스트를 저장합니다.', result)
    : '';
  textEncodingField('review').hidden = false;
}

async function saveTextEncoding() {
  if (pdfMergeBusy || !textEncodingPreview) return;
  const id = textEncodingPreview;
  showPdfJobControls('text-encoding-card');
  textEncodingField('temporary').textContent = '';
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  let target = '';
  try {
    const result = await pywebview.api.choose_text_encoding_path(textEncodingField('source').value);
    if (result.error) pdfMergeError(result.error);
    target = result.path;
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
  if (target && id === textEncodingPreview) {
    return runPdfJob('text-encoding-card', 1, () => pywebview.api.start_text_encoding_save(id, target), 'encoding-save');
  }
}

function resetStitchPreview() {
  stitchPreview = '';
  document.getElementById('stitch-review').hidden = true;
}

function renderStitchControls() {
  renderPdfOrderedInputs('stitch', stitchInputs, 2, resetStitchPreview);
  const field = name => document.getElementById('stitch-' + name);
  for (const name of ['direction', 'align', 'padding', 'format', 'background']) {
    field(name).disabled = pdfMergeBusy;
  }
  field('background').disabled ||= field('format').value === 'JPEG';
  field('preview').disabled = field('start').disabled || !field('padding').checkValidity();
  field('start').disabled = field('preview').disabled || !stitchPreview;
}

function updateStitchOptions(formatChanged = false) {
  if (formatChanged) document.getElementById('stitch-output').value = '';
  resetStitchPreview();
  if (document.getElementById('pdf-job-controls').parentElement.id === 'stitch-card') pdfMergeStatus('');
  renderStitchControls();
}

async function chooseStitchPaths(save) {
  if (pdfMergeBusy) return;
  showPdfJobControls('stitch-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const format = document.getElementById('stitch-format').value;
    const result = await pywebview.api.choose_pdf_paths(save, false, false, '', false, format);
    if (save && result.path) {
      document.getElementById('stitch-output').value = result.path;
    } else if (!save && result.paths?.length) {
      const paths = [...stitchInputs, ...result.paths];
      if (new Set(paths.map(path => path.toLowerCase())).size !== paths.length) {
        pdfMergeError('same');
        return;
      }
      if (paths.length > 32) {
        pdfMergeError('stitch_count');
        return;
      }
      stitchInputs.push(...result.paths);
    } else {
      return;
    }
    resetStitchPreview();
    pdfMergeStatus('');
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function previewPhotoStitch() {
  if (pdfMergeBusy) return;
  const value = name => document.getElementById('stitch-' + name).value;
  const options = {
    direction: value('direction'), align: value('align'),
    padding: document.getElementById('stitch-padding').valueAsNumber,
    format: value('format'), background: value('background'),
  };
  resetStitchPreview();
  return runPdfJob('stitch-card', stitchInputs.length,
    () => pywebview.api.preview_photo_stitch([...stitchInputs], value('output'), options), 'stitch');
}

function startPhotoStitch() {
  if (pdfMergeBusy || !stitchPreview) return;
  const id = stitchPreview;
  return runPdfJob('stitch-card', stitchInputs.length,
    () => pywebview.api.start_photo_stitch(id), 'stitch-save');
}

function renderTargetControls() {
  const field = name => document.getElementById('target-' + name);
  for (const name of ['open', 'size', 'unit', 'format', 'resize', 'save']) {
    field(name).disabled = pdfMergeBusy;
  }
  field('start').disabled = pdfMergeBusy || !field('source').value ||
    !field('output').value || !field('size').value.trim();
}

function updateTargetOptions(formatChanged = false) {
  if (formatChanged) document.getElementById('target-output').value = '';
  if (document.getElementById('pdf-job-controls').parentElement.id === 'target-card') pdfMergeStatus('');
  renderTargetControls();
}

async function chooseTargetPaths(save) {
  if (pdfMergeBusy) return;
  showPdfJobControls('target-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const format = document.getElementById('target-format').value;
    const result = await pywebview.api.choose_pdf_paths(save, false, false, '', false, '', format);
    if (result.path) {
      document.getElementById(save ? 'target-output' : 'target-source').value = result.path;
      pdfMergeStatus('');
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function startTargetImage() {
  if (pdfMergeBusy) return;
  const value = name => document.getElementById('target-' + name).value;
  const options = {
    target: value('size').trim(), unit: value('unit'), format: value('format'),
    allow_resize: document.getElementById('target-resize').checked,
  };
  return runPdfJob('target-card', 25,
    () => pywebview.api.start_fit_image_target(value('source'), value('output'), options), 'target');
}

function resetPrivacyResult() {
  document.getElementById('privacy-result').hidden = true;
  if (document.getElementById('pdf-job-controls').parentElement.id === 'privacy-card') pdfMergeStatus('');
}

async function choosePrivacyPaths(save) {
  if (pdfMergeBusy) return;
  showPdfJobControls('privacy-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const selected = await pywebview.api.choose_privacy_paths(save);
    if (save && selected.path) {
      document.getElementById('privacy-output').value = selected.path;
    } else if (!save && selected.paths?.length) {
      const paths = [...privacyInputs, ...selected.paths];
      if (new Set(paths.map(path => path.toLowerCase())).size !== paths.length) {
        pdfMergeError('same');
        return;
      }
      if (paths.length > 32) {
        pdfMergeError('privacy_count');
        return;
      }
      privacyInputs.push(...selected.paths);
    } else {
      return;
    }
    resetPrivacyResult();
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function startPhotoPrivacy() {
  if (pdfMergeBusy) return;
  resetPrivacyResult();
  return runPdfJob('privacy-card', privacyInputs.length, () => pywebview.api.start_photo_privacy(
    [...privacyInputs], document.getElementById('privacy-output').value,
    document.getElementById('privacy-keep-icc').checked), 'privacy');
}

function renderPhotoRotationControls() {
  const field = name => document.getElementById('photo-rotate-' + name);
  renderPdfOrderedInputs('photo-rotate', photoRotationInputs, 1, resetPhotoRotation, false);
  field('angle').disabled = field('icc').disabled = pdfMergeBusy;
  field('preview').disabled = field('start').disabled;
  field('start').disabled ||= !photoRotationPreview;
}

function resetPhotoRotation() {
  photoRotationPreview = '';
  document.getElementById('photo-rotate-review').hidden = true;
  document.getElementById('photo-rotate-result').hidden = true;
  document.getElementById('photo-rotate-start').disabled = true;
  if (document.getElementById('pdf-job-controls').parentElement.id === 'photo-rotate-card') pdfMergeStatus('');
}

async function choosePhotoRotationPaths(save) {
  return choosePhotoTransformPaths(save, 'photo-rotate');
}

async function choosePhotoTransformPaths(save, prefix) {
  if (pdfMergeBusy) return;
  const [inputs, reset, picker] = {
    'photo-rotate': [photoRotationInputs, resetPhotoRotation, 'choose_photo_rotation_paths'],
    'photo-crop': [photoCropInputs, resetPhotoCrop, 'choose_photo_crop_paths'],
    'photo-watermark': [photoWatermarkInputs, resetPhotoWatermark, 'choose_photo_watermark_paths'],
  }[prefix];
  showPdfJobControls(prefix + '-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const selected = await pywebview.api[picker](save);
    if (save && selected.path) {
      document.getElementById(prefix + '-output').value = selected.path;
    } else if (!save && selected.paths?.length) {
      const paths = [...inputs, ...selected.paths];
      if (new Set(paths.map(path => path.toLowerCase())).size !== paths.length) return pdfMergeError('same');
      if (paths.length > 32) return pdfMergeError('rotate_count');
      inputs.push(...selected.paths);
    } else {
      return;
    }
    reset();
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function previewPhotoRotation() {
  if (pdfMergeBusy) return;
  resetPhotoRotation();
  return runPdfJob('photo-rotate-card', photoRotationInputs.length, () => pywebview.api.preview_photo_rotation(
    [...photoRotationInputs], document.getElementById('photo-rotate-output').value,
    Number(document.getElementById('photo-rotate-angle').value),
    document.getElementById('photo-rotate-icc').checked), 'photo-rotate');
}

function startPhotoRotation() {
  if (pdfMergeBusy || !photoRotationPreview) return;
  const id = photoRotationPreview;
  resetPhotoRotation();
  return runPdfJob('photo-rotate-card', photoRotationInputs.length, () => pywebview.api.start_photo_rotation(id), 'photo-rotate');
}

function showPhotoRotationPreview(result) {
  document.getElementById('photo-rotate-heading').textContent =
    uiText('photo_rotate_review', '시계 방향 {angle}° · EXIF 보정 후 치수 → 결과 치수', result);
  document.getElementById('photo-rotate-plan').replaceChildren(...result.photos.map(photo => {
    const item = document.createElement('li');
    item.textContent = uiText('photo_rotate_dimensions',
      '{source} · {beforeWidth} × {beforeHeight} → {width} × {height} px · {name}',
      { ...photo, beforeWidth: photo.before_width, beforeHeight: photo.before_height });
    return item;
  }));
  document.getElementById('photo-rotate-review').hidden = false;
}

function showPhotoTransformResult(result, prefix) {
  const labels = {
    'photo-crop': {
      done: ['photo_crop_done', '자른 사본을 저장했습니다.'],
      cancelled: ['photo_crop_cancelled', '사진 자르기를 취소했습니다.'],
      failed: ['photo_crop_failed', '사진 자르기가 중단되었습니다.'],
    },
    'photo-rotate': {
      done: ['photo_rotate_done', '회전 사본을 저장했습니다.'],
      cancelled: ['photo_rotate_cancelled', '사진 회전을 취소했습니다.'],
      failed: ['photo_rotate_failed', '사진 회전이 중단되었습니다.'],
    },
    'photo-watermark': {
      done: ['photo_watermark_done', '워터마크 사본을 저장했습니다.'],
      cancelled: ['photo_watermark_cancelled', '워터마크 작업을 취소했습니다.'],
      failed: ['photo_watermark_failed', '워터마크 작업이 중단되었습니다.'],
    },
  };
  const label = labels[prefix][result.status];
  document.getElementById(prefix + '-summary').textContent = uiText(...label) + ' ' +
    uiText('privacy_totals', '저장 {completed}개 · 미완료 {pending}개 · ICC 보존 {icc}개',
      { completed: result.completed, pending: result.pending.length, icc: result.icc_kept });
  for (const [field, names] of [['saved', result.saved], ['pending', result.pending]]) {
    document.getElementById(prefix + '-' + field).replaceChildren(...names.map(name => {
      const item = document.createElement('li');
      item.textContent = name;
      return item;
    }));
    document.getElementById(prefix + '-' + field + '-group').hidden = !names.length;
  }
  document.getElementById(prefix + '-temporary').textContent = pdfTemporaryMessage(result.temporary);
  document.getElementById(prefix + '-result').hidden = false;
}

const photoCropInputs = [];
let photoCropPreview = '';

function photoCropField(name) {
  return document.getElementById('photo-crop-' + name);
}

function renderPhotoCropControls() {
  renderPdfOrderedInputs('photo-crop', photoCropInputs, 1, resetPhotoCrop, false);
  const custom = photoCropField('ratio').value === 'custom';
  photoCropField('custom').hidden = !custom;
  for (const name of ['ratio', 'anchor', 'icc', 'ratio-width', 'ratio-height']) {
    photoCropField(name).disabled = pdfMergeBusy;
  }
  photoCropField('preview').disabled = photoCropField('start').disabled;
  photoCropField('start').disabled ||= !photoCropPreview;
}

function resetPhotoCrop() {
  photoCropPreview = '';
  photoCropField('review').hidden = true;
  photoCropField('result').hidden = true;
  photoCropField('start').disabled = true;
  photoCropField('plan').replaceChildren();
  if (document.getElementById('pdf-job-controls').parentElement.id === 'photo-crop-card') pdfMergeStatus('');
}

function previewPhotoCrop() {
  if (pdfMergeBusy) return;
  resetPhotoCrop();
  const selected = photoCropField('ratio').value;
  const ratio = (selected === 'custom'
    ? [photoCropField('ratio-width').value, photoCropField('ratio-height').value] : selected.split(':')).map(Number);
  return runPdfJob('photo-crop-card', photoCropInputs.length, () => pywebview.api.preview_photo_crop(
    [...photoCropInputs], photoCropField('output').value, ratio, photoCropField('anchor').value,
    photoCropField('icc').checked), 'photo-crop');
}

function startPhotoCrop() {
  if (pdfMergeBusy || !photoCropPreview) return;
  const id = photoCropPreview;
  resetPhotoCrop();
  return runPdfJob('photo-crop-card', photoCropInputs.length, () => pywebview.api.start_photo_crop(id), 'photo-crop');
}

function photoRegionPreview(photo, width, height, dimOutside) {
  const [left, top, right, bottom] = photo.box;
  const frame = document.createElement('span');
  Object.assign(frame.style, { position: 'relative', display: 'inline-block', overflow: 'hidden', maxWidth: '100%' });
  const image = document.createElement('img');
  image.src = 'data:image/png;base64,' + photo.thumbnail;
  image.alt = '';
  Object.assign(image.style, { display: 'block', maxWidth: '100%' });
  const outline = document.createElement('span');
  outline.setAttribute('aria-hidden', 'true');
  Object.assign(outline.style, {
    position: 'absolute', left: (100 * left / width) + '%', top: (100 * top / height) + '%',
    width: (100 * (right - left) / width) + '%', height: (100 * (bottom - top) / height) + '%',
    outline: '1px solid white',
    boxShadow: dimOutside ? '0 0 0 240px rgba(0, 0, 0, .55)' : '0 0 0 1px rgba(0, 0, 0, .55)',
  });
  frame.append(image, outline);
  return frame;
}

function showPhotoCropPreview(result) {
  photoCropField('plan').replaceChildren(...result.photos.map(photo => {
    const item = document.createElement('li');
    const [left, top, right, bottom] = photo.box;
    const caption = document.createElement('p');
    caption.textContent = uiText('photo_crop_dimensions',
      '{source} · {beforeWidth} × {beforeHeight} → {width} × {height} px · ({left}, {top})–({right}, {bottom}) · {name}',
      { ...photo, beforeWidth: photo.before_width, beforeHeight: photo.before_height, left, top, right, bottom });
    item.append(caption, photoRegionPreview(photo, photo.before_width, photo.before_height, true));
    return item;
  }));
  photoCropField('review').hidden = false;
}

const photoWatermarkInputs = [];
let photoWatermarkPreview = '';

function photoWatermarkField(name) {
  return document.getElementById('photo-watermark-' + name);
}

function renderPhotoWatermarkControls() {
  const field = photoWatermarkField;
  renderPdfOrderedInputs('photo-watermark', photoWatermarkInputs, 1, resetPhotoWatermark, false);
  const isLogo = field('mode').value === 'logo';
  field('logo-settings').hidden = !isLogo;
  field('text-settings').hidden = isLogo;
  for (const name of ['mode', 'text', 'logo-open', 'color', 'anchor', 'scale', 'opacity', 'icc']) {
    field(name).disabled = pdfMergeBusy;
  }
  field('margin').disabled = pdfMergeBusy || field('anchor').value === 'center';
  field('preview').disabled = field('start').disabled ||
    !(isLogo ? field('logo').value : field('text').value.trim());
  field('start').disabled ||= !photoWatermarkPreview;
}

function resetPhotoWatermark() {
  photoWatermarkPreview = '';
  photoWatermarkField('review').hidden = true;
  photoWatermarkField('result').hidden = true;
  photoWatermarkField('start').disabled = true;
  photoWatermarkField('plan').replaceChildren();
  if (document.getElementById('pdf-job-controls').parentElement.id === 'photo-watermark-card') pdfMergeStatus('');
}

function photoWatermarkChanged() {
  resetPhotoWatermark();
  renderPhotoWatermarkControls();
}

async function choosePhotoWatermarkLogo() {
  if (pdfMergeBusy) return;
  showPdfJobControls('photo-watermark-card');
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  try {
    const selected = await pywebview.api.choose_photo_watermark_logo();
    if (selected.path) {
      photoWatermarkField('logo').value = selected.path;
      resetPhotoWatermark();
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function previewPhotoWatermark() {
  if (pdfMergeBusy) return;
  const field = photoWatermarkField;
  resetPhotoWatermark();
  const options = Object.fromEntries(['mode', 'text', 'logo', 'color', 'anchor'].map(name => [name, field(name).value]));
  for (const name of ['scale', 'opacity', 'margin']) options[name] = field(name).valueAsNumber;
  return runPdfJob('photo-watermark-card', photoWatermarkInputs.length, () => pywebview.api.preview_photo_watermark(
    [...photoWatermarkInputs], field('output').value, options, field('icc').checked), 'photo-watermark');
}

function startPhotoWatermark() {
  if (pdfMergeBusy || !photoWatermarkPreview) return;
  const id = photoWatermarkPreview;
  resetPhotoWatermark();
  return runPdfJob('photo-watermark-card', photoWatermarkInputs.length,
    () => pywebview.api.start_photo_watermark(id), 'photo-watermark');
}

function showPhotoWatermarkPreview(result) {
  const field = photoWatermarkField;
  field('font').textContent = result.font ? uiText('photo_watermark_font', '사용 글꼴 {font}', result) : '';
  field('font').hidden = !result.font;
  field('plan').replaceChildren(...result.photos.map(photo => {
    const item = document.createElement('li');
    const [left, top, right, bottom] = photo.box;
    const caption = document.createElement('p');
    caption.textContent = uiText('photo_watermark_region',
      '{source} · {width} × {height} px · 적용 영역 ({left}, {top})–({right}, {bottom}) · {name}',
      { ...photo, left, top, right, bottom });
    item.append(caption, photoRegionPreview(photo, photo.width, photo.height, false));
    return item;
  }));
  field('review').hidden = false;
}

function showPrivacyResult(result) {
  const outcome = {
    done: ['privacy_done', '저장을 완료했습니다.'],
    cancelled: ['privacy_cancelled', '작업을 취소했습니다.'],
    failed: ['privacy_failed', '작업이 중단되었습니다.'],
  }[result.status];
  const counts = uiText('privacy_totals', '저장 {completed}개 · 미완료 {pending}개 · ICC 보존 {icc}개',
    { completed: result.completed, pending: result.pending.length, icc: result.icc_kept });
  document.getElementById('privacy-summary').textContent = uiText(...outcome) + ' ' + counts;
  const pending = document.getElementById('privacy-pending');
  pending.replaceChildren(...result.pending.map(name => {
    const item = document.createElement('li');
    item.textContent = name;
    return item;
  }));
  document.getElementById('privacy-temporary').textContent = pdfTemporaryMessage(result.temporary);
  document.getElementById('privacy-result').hidden = false;
}

async function runPdfJob(card, files, startJob, kind = 'single') {
  if (pdfMergeBusy) return;
  showPdfJobControls(card);
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  const bar = document.getElementById('pdf-progress');
  const cancel = document.getElementById('pdf-cancel');
  try {
    const start = await startJob();
    if (!start.id) {
      pdfMergeError(start.error);
      return;
    }
    pdfMergeJob = start.id;
    if (kind === 'split') pdfSplitPreview = null;
    if (kind === 'edit-save') pdfEditPreview = null;
    if (kind === 'stitch-save') resetStitchPreview();
    cancel.hidden = cancel.disabled = false;
    bar.hidden = false;
    bar.max = ['split', 'privacy', 'render'].includes(kind) ? files : files + 2;
    if (kind === 'text' || kind === 'health') bar.removeAttribute('value');
    else bar.value = 0;
    while (true) {
      const result = await pywebview.api.get_pdf_merge(pdfMergeJob);
      if (kind === 'health' && Array.isArray(result.rows)) {
        showFileHealthResults(result, pdfMergeJob);
        pdfMergeStatus('');
        break;
      }
      if (kind === 'text' && result.status === 'empty') {
        showPdfTextReview(result);
        pdfMergeError('text_none');
        break;
      }
      if (result.status === 'preview') {
        if (kind === 'encoding') {
          textEncodingPreview = pdfMergeJob;
          showTextEncodingReview(result);
        } else if (kind === 'text') {
          pdfTextPreview = pdfMergeJob;
          showPdfTextReview(result);
        } else if (kind === 'edit') {
          pdfEditPreview = pdfMergeJob;
          showPdfEditPreview(result);
        } else if (kind === 'order-source') {
          pdfOrderSourceId = pdfMergeJob;
          pdfOrderPages = Array.from({ length: result.pages }, (_, index) => index + 1);
          showPdfOrderPages();
        } else if (kind === 'order') {
          pdfOrderPreview = pdfMergeJob;
          document.getElementById('pdf-reorder-review-order').textContent =
            uiText('pdf_edit_review_saved', '실제로 저장할 원본 페이지 · {range} ({count}쪽)',
              { range: compactPdfPages(result.saved), count: result.pages });
          document.getElementById('pdf-reorder-review-file').textContent =
            uiText('pdf_edit_review_file', '결과 파일명 · {name}', result);
          document.getElementById('pdf-reorder-review').hidden = false;
        } else if (kind === 'stitch') {
          stitchPreview = pdfMergeJob;
          document.getElementById('stitch-review-size').textContent =
            uiText('stitch_size', '결과 크기 · {width} × {height} px · {name}', result);
          document.getElementById('stitch-review').hidden = false;
        } else if (kind === 'photo-rotate') {
          photoRotationPreview = pdfMergeJob;
          showPhotoRotationPreview(result);
        } else if (kind === 'photo-crop') {
          photoCropPreview = pdfMergeJob;
          showPhotoCropPreview(result);
        } else if (kind === 'photo-watermark') {
          photoWatermarkPreview = pdfMergeJob;
          showPhotoWatermarkPreview(result);
        } else if (kind === 'render') {
          pdfRenderPreview = { id: pdfMergeJob, total: result.total };
          renderPdfImageRows('outputs', result.outputs);
          document.getElementById('pdf-render-review').hidden = false;
        } else {
          pdfSplitPreview = { id: pdfMergeJob, total: result.total };
          document.getElementById('pdf-split-count').textContent =
            uiText('pdf_split_planned', '생성 예정 {count}개', { count: result.total });
          renderPdfSplitRows('pdf-split-outputs', result.outputs);
        }
        pdfMergeStatus('');
        break;
      }
      if (kind === 'split' && result.pending) {
        showPdfSplitResult(result);
        if (result.status === 'failed') pdfMergeError(result.error, result.file);
        else pdfMergeStatus('');
        break;
      }
      if (kind === 'privacy' && result.pending) {
        showPrivacyResult(result);
        if (result.status === 'failed') pdfMergeError(result.error, result.file);
        else pdfMergeStatus('');
        break;
      }
      if (['photo-rotate', 'photo-crop', 'photo-watermark'].includes(kind) && result.pending) {
        showPhotoTransformResult(result, kind);
        if (result.status === 'failed') pdfMergeError(result.error, result.file);
        else pdfMergeStatus('');
        break;
      }
      if (kind === 'compress' && result.temporary) {
        showPdfCompressionResult(result);
        break;
      }
      if (kind === 'password' && result.temporary?.state !== undefined && result.temporary.state !== 'none') {
        pdfPasswordField('temporary').textContent = pdfTemporaryMessage(result.temporary);
      }
      if (kind === 'text-save' && result.temporary?.state && result.temporary.state !== 'none') {
        pdfTextField('temporary').textContent = pdfTemporaryMessage(result.temporary);
      }
      if (kind === 'encoding-save' && result.temporary?.state && result.temporary.state !== 'none') {
        textEncodingField('temporary').textContent = pdfTemporaryMessage(result.temporary);
      }
      if (kind === 'render' && result.pending) {
        showPdfImageResult(result);
        if (result.status === 'failed') pdfMergeError(result.error, result.file);
        else pdfMergeStatus('');
        break;
      }
      if (result.status === 'done') {
        if (kind === 'encoding-save') {
          pdfMergeStatus(uiText('encoding_saved', '변환 사본을 저장했습니다. {path}', result));
          break;
        }
        if (kind === 'text-save') {
          pdfMergeStatus(uiText('pdf_text_saved', 'UTF-8 TXT 사본을 저장했습니다. {path}', result));
          break;
        }
        if (kind === 'target') {
          pdfMergeStatus(uiText('target_done',
            '목표 {target}바이트 · 실제 {bytes}바이트 · {width} × {height} px · 품질 {quality} · {attempts}회 인코딩 · {path}',
            result));
          break;
        }
        pdfMergeStatus(kind === 'stitch-save'
          ? uiText('stitch_done', '{width} × {height} px로 저장했습니다. {path}', result)
          : uiText('pdf_done', '{pages}쪽을 저장했습니다. {path}', { pages: result.pages, path: result.path }));
        break;
      }
      if (result.status === 'cancelled') {
        const cancelled = {
          'stitch-card': ['stitch_cancelled', '사진 이어 붙이기를 취소했습니다. 결과 파일을 저장하지 않았습니다.'],
          'target-card': ['target_cancelled', '목표 용량 작업을 취소했습니다. 결과 파일을 저장하지 않았습니다.'],
          'photo-rotate-card': ['photo_rotate_cancelled', '사진 회전을 취소했습니다.'],
          'photo-crop-card': ['photo_crop_cancelled', '사진 자르기를 취소했습니다.'],
          'photo-watermark-card': ['photo_watermark_cancelled', '워터마크 작업을 취소했습니다.'],
          'pdf-render-card': ['pdf_render_cancelled', '이미지 변환을 취소했습니다. 완료 파일은 유지됩니다.'],
        };
        pdfMergeStatus(uiText(...(cancelled[card] || ['pdf_cancelled', 'PDF 작업을 취소했습니다. 결과 파일을 저장하지 않았습니다.'])));
        break;
      }
      if (result.error) {
        pdfMergeError(result.error, result.file);
        break;
      }
      if (kind === 'health') {
        const message = result.status === 'cancelling' ? uiText('pdf_cancelling', '')
          : uiText('health_progress', '{count}개 결과 확인 중', { count: result.completed });
        pdfMergeStatus([message, result.file].filter(Boolean).join(' · '));
        await new Promise(resolve => setTimeout(resolve, 180));
        continue;
      }
      const phases = { checking: '입력과 저장 위치를 확인하는 중…', reading: 'PDF를 읽는 중…',
        compressing: '페이지 스트림을 무손실 압축하는 중…', rendering: 'PDF 페이지를 이미지로 렌더링하는 중…',
        photo: '사진을 변환하는 중…',
        stitch_read: '사진을 읽는 중…', stitch_write: '사진을 임시 저장하는 중…',
        stitch_verify: '저장한 사진을 검증하는 중…',
        target_read: '이미지를 읽는 중…', target_encode: '목표 용량으로 인코딩하는 중…',
        target_write: '이미지를 임시 저장하는 중…', target_verify: '이미지와 실제 용량을 검증하는 중…',
        privacy_encoding: '사진을 방향 보정하고 다시 저장하는 중…',
        privacy_verify: '저장할 사진의 메타데이터를 다시 검사하는 중…',
        rotate_read: '사진의 방향과 치수를 확인하는 중…',
        rotate_write: '회전한 사진을 저장하는 중…',
        rotate_verify: '회전 사본을 다시 확인하는 중…',
        crop_read: '사진 방향과 자르기 영역을 확인하는 중…',
        crop_write: '자른 사진을 저장하는 중…',
        crop_verify: '자른 사본을 다시 확인하는 중…',
        watermark_read: '사진의 방향과 워터마크 영역을 확인하는 중…',
        watermark_write: '워터마크 사본을 저장하는 중…',
        watermark_verify: '저장한 워터마크 사본을 확인하는 중…',
        text_writing: 'TXT를 임시 저장하는 중…',
        text_verifying: 'TXT 내용을 확인하는 중…',
        encoding_reading: '텍스트를 읽고 인코딩을 검증하는 중…',
        encoding_writing: '변환 사본을 임시 저장하는 중…',
        encoding_verifying: '저장한 사본의 인코딩과 문자를 확인하는 중…',
        writing: 'PDF를 임시 저장하는 중…', verifying: '저장 결과를 검증하는 중…' };
      const message = (cancel.disabled || result.status === 'cancelling')
        ? uiText('pdf_cancelling', '취소 대기 중입니다. 현재 처리가 끝나면 중단합니다.')
        : uiText('pdf_phase_' + result.phase, phases[result.phase]);
      pdfMergeStatus(result.file ? message + ' ' + result.file : message);
      if (kind !== 'text') {
        bar.value = result.completed +
          (kind !== 'split' && ['verifying', 'stitch_verify', 'target_verify'].includes(result.phase) ? 1 : 0);
      }
      await new Promise(resolve => setTimeout(resolve, 180));
    }
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeJob = '';
    pdfMergeBusy = false;
    bar.hidden = true;
    renderPdfMergeInputs();
  }
}

async function cancelPdfMerge() {
  if (!pdfMergeJob) return;
  const button = document.getElementById('pdf-cancel');
  button.disabled = true;
  pdfMergeStatus(uiText('pdf_cancelling', '취소 대기 중입니다. 현재 처리가 끝나면 중단합니다.'));
  try {
    const result = await pywebview.api.cancel_pdf_merge(pdfMergeJob);
    if (!result.success) throw new Error('cancel');
  } catch {
    button.disabled = false;
    pdfMergeError('io');
  }
}

function quickNav(navId) {
  const navItem = document.querySelector(`.nav-item[onclick*="${navId}"]`);
  switchNav(navId, navItem);
}

function onDashboardCardClick(type) {
  quickNav('cleaner');
  if (type === 'safe') {
    switchCleanerSubtab('list');
    const sel = document.getElementById('c-filter-select');
    if (sel) {
      sel.value = 'SAFE';
      changeCleanerFilter();
    }
  } else if (type === 'review') {
    switchCleanerSubtab('list');
    const sel = document.getElementById('c-filter-select');
    if (sel) {
      sel.value = 'REVIEW';
      changeCleanerFilter();
    }
  } else if (type === 'top20') {
    switchCleanerSubtab('top20');
    switchTop20Mode('files');
    loadTop20Analysis();
  } else if (type === 'protected') {
    switchCleanerSubtab('list');
    const sel = document.getElementById('c-filter-select');
    if (sel) {
      sel.value = 'PROTECTED';
      changeCleanerFilter();
    }
  }
}

function onCleanerCardClick(type) {
  switchCleanerSubtab('list');
  const sel = document.getElementById('c-filter-select');
  if (!sel) return;

  let targetFilter = 'ALL';
  if (type === 'safe') targetFilter = 'SAFE';
  else if (type === 'review') targetFilter = 'REVIEW';
  else if (type === 'large') targetFilter = 'ANALYSIS';
  else if (type === 'protected') targetFilter = 'PROTECTED';

  if (sel.value === targetFilter) {
    sel.value = 'ALL';
  } else {
    sel.value = targetFilter;
  }
  changeCleanerFilter();
}

function updateCleanerCardHighlights() {
  const sel = document.getElementById('c-filter-select');
  const val = sel ? sel.value : 'ALL';
  const cards = {
    'SAFE': document.getElementById('cleaner-card-safe'),
    'REVIEW': document.getElementById('cleaner-card-review'),
    'ANALYSIS': document.getElementById('cleaner-card-large'),
    'PROTECTED': document.getElementById('cleaner-card-protected'),
  };
  Object.keys(cards).forEach((k) => {
    const el = cards[k];
    if (el) {
      if (k === val) {
        el.style.border = '2px solid var(--primary)';
        el.style.boxShadow = '0 0 0 1px var(--primary)';
        el.style.background = 'var(--primary-light)';
      } else {
        el.style.border = '';
        el.style.boxShadow = '';
        el.style.background = '';
      }
    }
  });
}

function applyFolderChoice(input, path) {
  if (input.id === 'file-search-root' && input.value !== path) invalidateFileSearchFilter();
  input.value = path;
  if (input.id === 'dup-folder-input') {
    onDupFolderChanged();
  } else if (input.id === 'dl-folder-input' || input.id === 'dl-collect-destination') {
    onDownloadsScopeChanged();
  }
}

const pendingNativeFolders = new Set();

async function browseFolder(inputId) {
  if (pendingNativeFolders.has(inputId) || !ensureApiReady(uiText("web_028", "폴더 선택"))) return;
  const input = document.getElementById(inputId);
  pendingNativeFolders.add(inputId);
  try {
    const chosen = await pywebview.api.choose_folder(input.value);
    if (!chosen || input.matches(':disabled')) return;
    if (inputId === 'protected-folder-path') {
      applyFolderChoice(input, chosen);
      return;
    }
    const result = await pywebview.api.change_folder_shortcut('select', chosen);
    if (result.error) throw new Error(result.error);
    if (!input.matches(':disabled')) applyFolderChoice(input, result.path);
    if (result.settings_error) alert(result.settings_error);
  } catch (error) {
    alert(uiText("web_029", "폴더 선택 오류 · {p1}", { p1: (error.message || error) }));
  } finally {
    pendingNativeFolders.delete(inputId);
  }
}

function installFolderQuickAccess() {
  if (typeof pywebview.api.get_folder_shortcuts !== 'function') return;
  for (const browse of document.querySelectorAll('button[onclick^="browseFolder("], button[onclick="addCollectionFolder()"]')) {
    if (browse.nextElementSibling?.hasAttribute('data-folder-quick')) continue;
    const match = /^browseFolder\('([^']+)'\)$/.exec(browse.getAttribute('onclick'));
    const inputId = match?.[1];
    if (inputId === 'protected-folder-path') continue;
    const quick = document.createElement('button');
    quick.type = 'button';
    quick.className = 'btn btn-outline btn-sm';
    quick.dataset.folderQuick = inputId || 'dl-collect-sources';
    quick.dataset.uiText = 'web_030';
    quick.textContent = uiText("web_030", "빠른 접근");
    quick.onclick = () => {
      if (browse.matches(':disabled') || pendingNativeFolders.has(quick.dataset.folderQuick)) return;
      if (inputId) {
        const input = document.getElementById(inputId);
        showFolderQuickAccess(input.value, path => {
          if (!input.matches(':disabled')) applyFolderChoice(input, path);
        });
      } else {
        const scope = readDownloadsScope();
        if (scope.collection && !downloadsMoving) {
          showFolderQuickAccess(scope.folder, path => applyCollectionFolderChoice(scope, path));
        }
      }
    };
    browse.after(quick);
  }
}

function showFolderQuickAccess(currentPath, apply) {
  if (document.getElementById('folder-quick-dialog')) return;
  const dialog = document.createElement('dialog');
  dialog.id = 'folder-quick-dialog';
  dialog.className = 'modal-dialog';
  dialog.setAttribute('aria-labelledby', 'folder-quick-title');
  dialog.innerHTML = `
    <div class="modal-header">
      <strong class="modal-title" id="folder-quick-title">${escapeHtml(uiText("markup_79_1", "폴더 빠른 접근"))}</strong>
      <button type="button" class="btn btn-outline btn-sm" data-close>${escapeHtml(uiText("markup_79_2", "닫기"))}</button>
    </div>
    <div class="modal-body">
      <p role="status" data-status></p>
      <button type="button" class="btn btn-outline btn-sm" data-add>${escapeHtml(uiText("markup_79_3", "입력 경로를 즐겨찾기에 추가"))}</button>
      <div data-lists></div>
    </div>`;
  document.body.append(dialog);
  dialog.addEventListener('close', () => dialog.remove());
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  const status = dialog.querySelector('[data-status]');
  const lists = dialog.querySelector('[data-lists]');
  const add = dialog.querySelector('[data-add]');
  add.disabled = !currentPath.trim();
  add.title = currentPath;
  let busy = false;

  async function change(action, path) {
    if (busy || !dialog.open) return;
    busy = true;
    try {
      const result = await pywebview.api.change_folder_shortcut(action, path);
      if (!dialog.open) return;
      if (result.error) throw new Error(result.error);
      if (action === 'select') {
        apply(result.path);
        if (result.settings_error) status.textContent = result.settings_error;
        else dialog.close();
        return;
      }
      const message = action === 'add_favorite'
        ? (result.changed ? uiText("web_031", "즐겨찾기에 추가했습니다.") : uiText("web_032", "이미 등록된 즐겨찾기입니다."))
        : (result.changed ? uiText("web_033", "목록에서 해제했습니다.") : uiText("web_034", "이미 해제된 경로입니다."));
      await refresh(message);
    } catch (error) {
      if (dialog.open) status.textContent = error.message || String(error);
    } finally {
      busy = false;
    }
  }

  async function refresh(message = '') {
    try {
      const result = await pywebview.api.get_folder_shortcuts();
      if (!dialog.open) return;
      status.textContent = result.settings_error || message;
      lists.replaceChildren();
      for (const [group, title] of [['quick', uiText("web_detail_84", "기본 폴더")], ['favorites', uiText("web_detail_85", "즐겨찾기")], ['recent', uiText("web_detail_86", "최근 폴더")]]) {
        const heading = document.createElement('h4');
        heading.textContent = group === 'favorites' ? `${title} (${result[group].length}/5)` : title;
        const list = document.createElement('ul');
        list.dataset.folderGroup = group;
        for (const entry of result[group]) {
          const row = document.createElement('li');
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'btn btn-outline btn-sm';
          button.textContent = entry.label;
          button.title = entry.path;
          button.disabled = Boolean(entry.reason);
          button.onclick = () => change('select', entry.path);
          row.append(button, ` ${entry.path}`);
          if (entry.reason) row.append(` · ${entry.reason}`);
          if (group !== 'quick') {
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'btn btn-outline btn-sm';
            remove.textContent = uiText("web_035", "해제");
            remove.setAttribute('aria-label', uiText("web_036", "{p1} {p2} 해제", { p1: (entry.label), p2: (title) }));
            remove.onclick = () => change(group === 'favorites' ? 'remove_favorite' : 'remove_recent', entry.path);
            row.append(' ', remove);
          }
          row.style.overflowWrap = 'anywhere';
          list.append(row);
        }
        if (!result[group].length) {
          const item = document.createElement('li');
          item.textContent = uiText("web_037", "저장된 폴더가 없습니다.");
          list.append(item);
        }
        lists.append(heading, list);
      }
    } catch (error) {
      if (dialog.open) status.textContent = uiText("web_038", "폴더 바로가기 조회 오류 · {p1}", { p1: (error.message || error) });
    }
  }

  add.onclick = () => change('add_favorite', currentPath);
  status.textContent = uiText("web_039", "폴더 목록을 불러오는 중…");
  dialog.showModal();
  refresh();
}

function browseZipFile(inputId) {
  if (!ensureApiReady(uiText("web_040", "ZIP 파일 선택"))) return;
  pywebview.api.choose_file([[uiText("web_detail_93", "ZIP 파일"), '*.zip']]).then((chosen) => {
    if (chosen) document.getElementById(inputId).value = chosen;
  });
}

function browseExifFile() {
  if (!ensureApiReady(uiText("web_041", "사진 파일 선택"))) return;
  pywebview.api.choose_file([[uiText("web_detail_95", "이미지 파일"), '*.jpg;*.jpeg;*.png;*.webp;*.tiff']]).then((chosen) => {
    if (chosen) {
      document.getElementById('exif-file-input').value = chosen;
      readExifAction();
    }
  });
}

// -------------------------------------------------------------
// 3. View 2: 디스크·파일 정리
// -------------------------------------------------------------
let cleanerScanPerformed = false;

function switchCleanerSubtab(tabKey, btn) {
  document.querySelectorAll('#view-cleaner .segment-item').forEach((b) => b.classList.remove('active'));
  const targetBtn = btn || document.querySelector(`#view-cleaner .segment-item[onclick*="${tabKey}"]`);
  if (targetBtn) targetBtn.classList.add('active');

  document.getElementById('c-subtab-list').style.display = tabKey === 'list' ? 'flex' : 'none';
  document.getElementById('c-subtab-top20').style.display = tabKey === 'top20' ? 'flex' : 'none';
  document.getElementById('c-subtab-empty').style.display = tabKey === 'empty' ? 'flex' : 'none';
  document.getElementById('c-subtab-zero').style.display = tabKey === 'zero' ? 'flex' : 'none';
  document.getElementById('c-subtab-search').style.display = tabKey === 'search' ? 'flex' : 'none';

  if (tabKey === 'top20') loadTop20Analysis();
  if (tabKey === 'search') {
    const root = document.getElementById('file-search-root');
    if (!root.value) root.value = document.getElementById('cleaner-path').value;
  }
}

let fileSearchId = null;
let fileSearchBusy = false;
let fileSearchPageRequest = 0;
let fileSearchFilteredId = null;
let fileSearchFilterBusy = false;
let fileSearchCanFilter = false;
let fileSearchFilterInvalidated = false;
const fileSearchSelected = new Set();

function installFileSearchFilter() {
  if (typeof pywebview.api.filter_file_search !== 'function' || document.getElementById('file-search-filter')) return;
  const form = document.getElementById('file-search-form');
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn btn-outline';
  button.id = 'file-search-filter';
  button.dataset.uiText = 'search_filter';
  button.textContent = uiText('search_filter', '결과 내 검색');
  button.disabled = true;
  const note = document.createElement('p');
  note.id = 'file-search-filter-note';
  note.dataset.uiText = 'search_filter_note';
  note.textContent = uiText('search_filter_note', '이전 완료 목록 기준 · 실행 시 재확인. 신규·변경 파일은 검색 시작으로 확인하세요.');
  button.setAttribute('aria-describedby', note.id);
  document.getElementById('file-search-cancel').after(button);
  form.append(note);
  button.onclick = filterFileSearch;
  form.elements.root.addEventListener('input', invalidateFileSearchFilter);
  form.elements.recursive.addEventListener('change', invalidateFileSearchFilter);
  form.addEventListener('reset', invalidateFileSearchFilter);
}

function invalidateFileSearchFilter() {
  fileSearchFilterInvalidated = true;
  fileSearchCanFilter = false;
  if (fileSearchId && typeof pywebview.api.invalidate_file_search_filter === 'function') {
    void pywebview.api.invalidate_file_search_filter(fileSearchId).catch(() => {});
  }
  if (fileSearchFilteredId || fileSearchFilterBusy) {
    fileSearchPageRequest++;
    fileSearchSelected.clear();
    document.getElementById('file-search-rows').replaceChildren();
    document.getElementById('file-search-prev').disabled = true;
    document.getElementById('file-search-next').disabled = true;
    document.getElementById('file-search-page').textContent = '';
    document.getElementById('file-search-action-status').textContent = '';
    document.getElementById('file-search-status').textContent = uiText('search_filter_invalid', '이전 완료 목록을 사용할 수 없습니다. 새 검색을 실행하세요.');
  }
  setFileSearchBusy(fileSearchBusy);
}

function installFileVersions() {
  const form = document.getElementById('file-search-form');
  if (!form || document.getElementById('file-versions') || !pywebview.api.start_file_versions) return;

  const panel = document.createElement('details');
  panel.id = 'file-versions';
  panel.className = 'help-section-card';
  panel.innerHTML = `
    <summary><!--ui:panel_02-->파일 버전 계보 분석</summary>
    <p><!--ui:panel_03-->위에서 선택한 폴더와 하위 폴더 옵션을 사용합니다. 같은 기준 이름과 확장자를 묶고, 같은 용량끼리만 내용을 비교합니다. 수정일은 비교용이며 원본 여부는 미확정입니다.</p>
    <div class="control-bar" style="flex-wrap: wrap;">
      <button type="button" class="btn btn-primary" id="file-versions-start"><!--ui:panel_04-->버전 분석 시작</button>
      <button type="button" class="btn btn-outline" id="file-versions-cancel" disabled><!--ui:panel_05-->분석 취소</button>
    </div>
    <div class="progress-track" hidden><div class="progress-bar" id="file-versions-progress"></div></div>
    <p id="file-versions-status" role="status"></p>
    <ul id="file-versions-errors" hidden></ul>
    <div class="control-bar" style="flex-wrap: wrap;">
      <button type="button" class="btn btn-outline btn-sm" id="file-versions-prev" disabled><!--ui:panel_06-->이전 페이지</button>
      <button type="button" class="btn btn-outline btn-sm" id="file-versions-next" disabled><!--ui:panel_07-->다음 페이지</button>
      <span id="file-versions-page"></span>
    </div>
    <div style="overflow-x: auto;" hidden>
      <table data-ui-aria-label="panel_01" class="data-table" aria-label="파일 버전 비교 결과">
        <thead><tr><th><!--ui:panel_08-->버전 그룹</th><th><!--ui:panel_09-->파일명</th><th><!--ui:panel_10-->경로</th><th><!--ui:panel_11-->수정일</th><th><!--ui:panel_12-->용량</th><th><!--ui:panel_13-->관계 및 근거</th></tr></thead>
        <tbody id="file-versions-rows"></tbody>
      </table>
    </div>`;
  form.after(panel);

  const find = name => panel.querySelector('#file-versions-' + name);
  const start = find('start');
  const cancel = find('cancel');
  const status = find('status');
  const bar = find('progress');
  const errors = find('errors');
  const rows = find('rows');
  const table = rows.closest('table').parentElement;
  const prev = find('prev');
  const next = find('next');
  const pageLabel = find('page');
  const number = value => value.toLocaleString('ko-KR');
  let searchId = null;
  let request = 0;
  let busy = false;

  function setBusy(active) {
    busy = active;
    start.disabled = active;
    cancel.disabled = !active || !searchId;
  }

  function clearResults() {
    rows.replaceChildren();
    errors.replaceChildren();
    errors.hidden = true;
    table.hidden = true;
    prev.disabled = next.disabled = true;
    pageLabel.textContent = '';
  }

  function showProgress(result) {
    const hashing = result.phase === 'hashing';
    const labels = { searching: '파일 확인 중…', grouping: '버전 그룹 만드는 중…' };
    const message = result.status === 'cancelling' ? uiText("web_042", "분석 취소 처리 중…") : hashing
      ? uiText("web_043", "내용 비교 중 · {p1} / {p2}개 파일 확인", { p1: (number(result.hashed_files)), p2: (number(result.hash_total)) })
      : uiLabel(labels[result.phase]);
    if (status.textContent !== message) status.textContent = message;
    const totalBytes = hashing ? BigInt(result.hash_bytes_total) : 0n;
    if (totalBytes > 0n && result.status === 'running') {
      setScanMeter(bar, 'measured', Number(BigInt(result.hashed_bytes) * 100n / totalBytes));
    } else {
      setScanMeter(bar, 'indeterminate');
    }
  }

  function renderResults(result) {
    setBusy(false);
    bar.parentElement.hidden = true;
    const labels = { completed: '분석 완료', partial: '부분 완료', cancelled: '분석 취소', failed: '분석 실패' };
    const kinds = { duplicate: '완전 중복', related: '추정 관련', unverified: '미확인' };
    const { duplicate, related, unverified } = result.counts;
    const summary = uiText('version_summary', '{groups}그룹 / {files}개 파일 · 완전 중복 {sets}묶음 {duplicate}개 · 추정 관련 {related}개 · 미확인 {unverified}개 · 보호 제외 {protected}건 · 오류 {errors}건', {
      groups: number(result.group_count), files: number(result.count), sets: number(result.duplicate_sets),
      duplicate: number(duplicate), related: number(related), unverified: number(unverified),
      protected: number(result.protected_count), errors: number(result.error_count),
    });
    status.textContent = [uiLabel(labels[result.status]), summary].join(' · ');
    errors.replaceChildren();
    for (const [path, reason] of result.errors) {
      const item = document.createElement('li');
      item.textContent = `${path} · ${reason}`;
      errors.append(item);
    }
    errors.hidden = !result.errors.length;
    rows.replaceChildren();
    for (const item of result.rows) {
      const row = rows.insertRow();
      const relationship = item.duplicate_set === null ? uiLabel(kinds[item.kind])
        : `${uiLabel(kinds[item.kind])} ${item.group}-${item.duplicate_set}`;
      const values = [
        uiText("web_detail_112", "{p1}. {p2} ({p3}개)", { p1: (item.group), p2: (item.title), p3: (number(item.group_size)) }), item.name, item.path, item.modified,
        `${number(BigInt(item.size_bytes))} B`, `${relationship} · ${item.reason}`,
      ];
      for (const value of values) {
        const cell = row.insertCell();
        cell.textContent = value;
        cell.style.overflowWrap = 'anywhere';
      }
    }
    table.hidden = !result.rows.length;
    prev.disabled = result.page === 0;
    next.disabled = result.page + 1 >= result.pages;
    prev.onclick = () => loadPage(result.page - 1);
    next.onclick = () => loadPage(result.page + 1);
    pageLabel.textContent = result.count ? `${result.page + 1} / ${result.pages}` : '';
  }

  async function loadPage(page) {
    const token = ++request;
    try {
      const result = await pywebview.api.get_file_versions(searchId, page);
      if (token !== request) return;
      if (result.error) throw new Error(result.error);
      if (result.status === 'running' || result.status === 'cancelling') {
        showProgress(result);
        setTimeout(() => { if (token === request) loadPage(page); }, 180);
      } else {
        renderResults(result);
      }
    } catch (error) {
      if (token !== request) return;
      setBusy(false);
      bar.parentElement.hidden = true;
      status.textContent = uiText("web_044", "분석 결과 조회 실패 · {p1}", { p1: (error.message || error) });
    }
  }

  start.onclick = async () => {
    const root = form.elements.root;
    if (busy || !root.reportValidity() || !ensureApiReady(uiText("web_045", "파일 버전 계보 분석"))) return;
    request++;
    searchId = null;
    clearResults();
    setBusy(true);
    bar.parentElement.hidden = false;
    setScanMeter(bar, 'indeterminate');
    status.textContent = uiText("web_046", "파일 확인 중…");
    try {
      const result = await pywebview.api.start_file_versions(root.value.trim(), form.elements.recursive.checked);
      if (result.error) throw new Error(result.error);
      searchId = result.search_id;
      setBusy(true);
      await loadPage(0);
    } catch (error) {
      setBusy(false);
      bar.parentElement.hidden = true;
      status.textContent = uiText("web_047", "분석 시작 실패 · {p1}", { p1: (error.message || error) });
    }
  };
  cancel.onclick = async () => {
    cancel.disabled = true;
    const id = searchId;
    try {
      const result = await pywebview.api.cancel_file_versions(id);
      if (result.error) throw new Error(result.error);
    } catch (error) {
      if (id !== searchId || !busy) return;
      cancel.disabled = false;
      status.textContent = uiText("web_048", "취소 요청 실패 · {p1}", { p1: (error.message || error) });
    }
  };
}

function installRelatedDocuments() {
  const form = document.getElementById('file-search-form');
  if (!form || document.getElementById('related-documents') || !pywebview.api.start_related_documents) return;
  const panel = document.createElement('details');
  panel.id = 'related-documents';
  panel.className = 'help-section-card';
  panel.innerHTML = `
    <summary><!--ui:panel_15-->관련 문서 자동 그룹 추천</summary>
    <p><!--ui:panel_16-->위 폴더와 하위 폴더 설정으로 지원 문서 전체를 확인합니다. 각 그룹의 문서는 파일명의 핵심 식별어를 직접 공유합니다. 한 문서가 여러 추천에 속할 수 있으며 본문과 실제 업무 관계는 미확인입니다.</p>
    <p><!--ui:panel_17-->지원 형식은 PDF, HWP, HWPX, DOC, DOCX, XLS, XLSX, PPT, PPTX, TXT, CSV, RTF, ODT, ODS, ODP입니다.</p>
    <div class="control-bar" style="flex-wrap: wrap;">
      <button type="button" class="btn btn-primary" id="related-documents-start"><!--ui:panel_18-->관련 문서 추천 시작</button>
      <button type="button" class="btn btn-outline" id="related-documents-cancel" disabled><!--ui:panel_19-->추천 취소</button>
    </div>
    <div class="progress-track" hidden><div class="progress-bar" id="related-documents-progress"></div></div>
    <p id="related-documents-status" role="status"></p>
    <ul id="related-documents-errors" hidden></ul>
    <div id="related-documents-pages" hidden>
      <button type="button" class="btn btn-outline btn-sm" id="related-documents-prev"><!--ui:panel_06-->이전 페이지</button>
      <button type="button" class="btn btn-outline btn-sm" id="related-documents-next"><!--ui:panel_07-->다음 페이지</button>
      <span id="related-documents-page"></span>
    </div>
    <div style="overflow-x: auto;" hidden>
      <table data-ui-aria-label="panel_14" class="data-table" aria-label="관련 문서 추천 결과">
        <thead><tr><th><!--ui:panel_20-->추천 그룹</th><th><!--ui:panel_09-->파일명</th><th><!--ui:panel_10-->경로</th><th><!--ui:panel_21-->종류</th><th><!--ui:panel_11-->수정일</th><th><!--ui:panel_12-->용량</th><th><!--ui:panel_22-->추천 근거</th></tr></thead>
        <tbody id="related-documents-rows"></tbody>
      </table>
    </div>`;
  document.getElementById('file-versions')?.after(panel);
  if (!panel.isConnected) form.after(panel);

  const find = name => panel.querySelector('#related-documents-' + name);
  const start = find('start');
  const cancel = find('cancel');
  const bar = find('progress');
  const status = find('status');
  const errors = find('errors');
  const rows = find('rows');
  const table = rows.closest('table').parentElement;
  const pages = find('pages');
  const prev = find('prev');
  const next = find('next');
  const number = value => value.toLocaleString('ko-KR');
  let searchId = null;
  let request = 0;
  let busy = false;

  function setBusy(active) {
    busy = active;
    start.disabled = active;
    cancel.disabled = !active || !searchId;
    bar.parentElement.hidden = !active;
  }

  function showProgress(result) {
    const labels = { searching: '지원 문서 찾는 중…', indexing: '핵심 식별어 확인 중…', grouping: '추천 그룹 정리 중…' };
    const label = uiLabel(result.status === 'cancelling' ? '취소 처리 중…' : labels[result.phase]);
    const message = uiText("web_049", "{p1} · 후보 {p2}개", { p1: (label), p2: (number(result.candidate_count)) });
    if (status.textContent !== message) status.textContent = message;
    if (result.status === 'running' && result.phase === 'indexing' && result.candidate_count) {
      setScanMeter(bar, 'measured', Math.floor(result.processed * 100 / result.candidate_count));
    } else {
      setScanMeter(bar, 'indeterminate');
    }
    if (result.status === 'cancelling') cancel.disabled = true;
  }

  function render(result) {
    setBusy(false);
    const labels = {
      completed: '추천 완료', partial: '부분 추천 · 접근할 수 있는 범위의 결과',
      cancelled: '추천 취소 · 결과 미확정', failed: '추천 실패',
    };
    const summary = () => uiText('document_summary', '확인한 후보 {candidates}개 · {groups}그룹 · 추천 문서 {documents}개 · 결과 {rows}행 · 보호 제외 {protected}건 · 오류 {errors}건', {
      candidates: number(result.candidate_count), groups: number(result.group_count), documents: number(result.document_count),
      rows: number(result.count), protected: number(result.protected_count), errors: number(result.error_count),
    });
    status.textContent = result.status === 'limit'
      ? uiText("web_050", "후보 {p1}개 초과 · 더 작은 폴더를 선택하거나 하위 폴더 포함을 해제하세요.", { p1: (number(result.limit)) })
      : [uiLabel(labels[result.status]), summary()].join(' · ');
    errors.replaceChildren();
    for (const [path, reason] of result.errors) {
      const item = document.createElement('li');
      item.textContent = `${path} · ${reason}`;
      errors.append(item);
    }
    errors.hidden = !result.errors.length;
    rows.replaceChildren();
    for (const item of result.rows) {
      const row = rows.insertRow();
      const cells = [
        uiText("web_detail_130", "{p1}. {p2} ({p3}개)", { p1: (number(item.group)), p2: (item.identifiers.join(', ')), p3: (number(item.group_size)) }),
        item.name, item.path, item.kind, item.modified, `${number(BigInt(item.size_bytes))} B`, item.reason,
      ];
      for (const value of cells) {
        const cell = row.insertCell();
        cell.textContent = value;
        cell.style.overflowWrap = 'anywhere';
      }
    }
    table.hidden = !result.rows.length;
    pages.hidden = result.pages <= 1;
    find('page').textContent = `${result.page + 1} / ${result.pages}`;
    prev.disabled = result.page === 0;
    next.disabled = result.page + 1 >= result.pages;
    prev.onclick = () => loadPage(result.page - 1);
    next.onclick = () => loadPage(result.page + 1);
  }

  async function loadPage(page = 0) {
    const token = ++request;
    try {
      const result = await pywebview.api.get_related_documents(searchId, page);
      if (token !== request) return;
      if (result.error) throw new Error(result.error);
      if (result.status === 'running' || result.status === 'cancelling') {
        showProgress(result);
        setTimeout(() => { if (token === request) loadPage(page); }, 180);
      } else {
        render(result);
      }
    } catch (error) {
      if (token !== request) return;
      setBusy(false);
      status.textContent = uiText("web_051", "추천 결과 조회 실패 · {p1}", { p1: (error.message || error) });
    }
  }

  start.onclick = async () => {
    const root = form.elements.root;
    if (busy || !root.reportValidity() || !ensureApiReady(uiText("web_052", "관련 문서 추천"))) return;
    request++;
    searchId = null;
    rows.replaceChildren();
    errors.replaceChildren();
    table.hidden = pages.hidden = errors.hidden = true;
    setBusy(true);
    setScanMeter(bar, 'indeterminate');
    status.textContent = uiText("web_053", "지원 문서 찾는 중…");
    try {
      const result = await pywebview.api.start_related_documents(root.value.trim(), form.elements.recursive.checked);
      if (result.error) throw new Error(result.error);
      searchId = result.search_id;
      setBusy(true);
      await loadPage();
    } catch (error) {
      setBusy(false);
      status.textContent = uiText("web_054", "추천 시작 실패 · {p1}", { p1: (error.message || error) });
    }
  };

  cancel.onclick = async () => {
    cancel.disabled = true;
    const id = searchId;
    try {
      const result = await pywebview.api.cancel_related_documents(id);
      if (result.error) throw new Error(result.error);
    } catch (error) {
      if (id !== searchId || !busy) return;
      cancel.disabled = false;
      status.textContent = uiText("web_055", "취소 요청 실패 · {p1}", { p1: (error.message || error) });
    }
  };
}

function listingButton(label, action) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn btn-outline btn-sm';
  button.textContent = label;
  button.onclick = () => action(button);
  return button;
}

async function runListingAction(button, source, resultId, operation, ids, format, stableIds = false) {
  const status = document.getElementById(source === 'search' ? 'file-search-action-status' : 'cleaner-listing-status');
  if (!resultId || (Array.isArray(ids) && !ids.length)) {
    status.textContent = uiText("web_056", "먼저 검사 또는 검색을 실행하고 결과를 선택하세요.");
    return;
  }
  button.disabled = true;
  try {
    if (operation === 'export') {
      const result = await pywebview.api.export_listing(source, resultId, ids, format, stableIds);
      if (result.cancelled) {
        status.textContent = uiText("web_057", "저장을 취소했습니다.");
        return;
      }
      if (!result.saved) throw new Error(result.error);
      const note = result.converted ? uiText("web_detail_138", " · CSV 수식 위험 문자 {p1}개 셀을 텍스트로 보호했습니다.", { p1: (result.converted) }) : '';
      status.textContent = uiText("web_058", "{p1}개 ({p2}) 저장 · {p3}{p4}", { p1: (result.count), p2: (result.status), p3: (result.path), p4: (note) });
    } else if (operation === 'parent') {
      const result = await pywebview.api.open_listing_parent(source, resultId, ids[0]);
      if (!result.success) throw new Error(result.error);
      status.textContent = uiText("web_059", "탐색기에 상위 폴더 열기를 요청했습니다.");
    } else {
      const result = await pywebview.api.copy_listing_paths(source, resultId, ids, stableIds);
      if (!result.success) throw new Error(result.error);
      status.textContent = uiText("web_060", "경로 {p1}개를 클립보드에 복사했습니다.", { p1: (result.count) });
    }
  } catch (error) {
    status.textContent = error.message || String(error);
  } finally {
    button.disabled = false;
  }
}

function installListingActions() {
  if (typeof pywebview.api.export_listing !== 'function' || document.getElementById('search-listing-tools')) return;
  const cleanerStatus = document.createElement('p');
  cleanerStatus.id = 'cleaner-listing-status';
  cleanerStatus.setAttribute('role', 'status');
  for (const [source, anchor, currentId, selected] of [
    ['search', document.getElementById('file-search-errors'),
      () => fileSearchFilterInvalidated && fileSearchFilteredId ? null : fileSearchFilteredId || fileSearchId,
      () => fileSearchSelected],
    ['cleaner', document.querySelector('#c-subtab-list .table-header-bar'), () => cleanerScanResults?.result_id, () => cleanerSelectedPaths],
  ]) {
    const toolbar = document.createElement('div');
    toolbar.className = 'control-bar';
    toolbar.style.flexWrap = 'wrap';
    toolbar.id = `${source}-listing-tools`;
    toolbar.innerHTML = `
      <select data-ui-aria-label="panel_23" class="select-box" aria-label="복사 및 내보내기 범위">
        <option value="selected"><!--ui:panel_25-->선택한 결과</option>
        <option value="all"><!--ui:panel_26-->전체 결과 (모든 페이지)</option>
      </select>
      <select data-ui-aria-label="panel_24" class="select-box" aria-label="내보내기 형식">
        <option value="csv">CSV</option><option value="txt">TXT</option>
      </select>`;
    const [scope, format] = toolbar.querySelectorAll('select');
    const ids = () => scope.value === 'all' ? null : [...selected()];
    const save = listingButton(uiText("web_061", "목록 내보내기"), button => runListingAction(
      button, source, currentId(), 'export', ids(), format.value, source === 'search'));
    save.dataset.uiText = 'web_061';
    save.dataset.uiTitle = 'web_062';
    save.title = uiText("web_062", "새 파일에 저장합니다. CSV의 수식 시작 문자는 텍스트로 보호합니다.");
    const copy = listingButton(uiText("web_063", "경로 복사"), button => runListingAction(
      button, source, currentId(), 'copy', ids(), undefined, source === 'search'));
    copy.dataset.uiText = 'web_063';
    toolbar.append(copy, save);
    anchor.after(toolbar);
    if (source === 'cleaner') toolbar.after(cleanerStatus);
  }
  const detail = document.createElement('div');
  detail.className = 'control-bar';
  detail.id = 'cleaner-detail-listing-tools';
  document.getElementById('c-detail-panel').append(detail);
}

function setFileSearchBusy(busy) {
  fileSearchBusy = busy;
  document.getElementById('file-search-fields').disabled = busy;
  document.getElementById('file-search-start').disabled = busy;
  document.getElementById('file-search-cancel').disabled = !busy || !fileSearchId || fileSearchFilterBusy;
  const filter = document.getElementById('file-search-filter');
  if (filter) filter.disabled = busy || !fileSearchCanFilter;
  const filteredInvalid = !!fileSearchFilteredId && fileSearchFilterInvalidated;
  document.getElementById('search-listing-tools')?.toggleAttribute('inert', busy || filteredInvalid);
  document.getElementById('file-search-rows').toggleAttribute('inert', fileSearchFilterBusy);
  syncSearchToolTransfer();
}

function readFileSearchOptions() {
  const form = document.getElementById('file-search-form');
  const { root, ...options } = Object.fromEntries(new FormData(form));
  options.recursive = form.elements.recursive.checked;
  return { root: root.trim(), options };
}

async function startFileSearch() {
  if (fileSearchBusy || !ensureApiReady(uiText("web_064", "통합 파일 검색"))) return;
  const { root, options } = readFileSearchOptions();
  invalidateFileSearchFilter();
  fileSearchFilterInvalidated = false;
  fileSearchFilteredId = null;
  fileSearchPageRequest++;
  fileSearchId = null;
  fileSearchSelected.clear();
  setFileSearchBusy(true);
  document.getElementById('file-search-rows').replaceChildren();
  document.getElementById('file-search-errors').replaceChildren();
  document.getElementById('file-search-errors').hidden = true;
  document.getElementById('file-search-prev').disabled = true;
  document.getElementById('file-search-next').disabled = true;
  document.getElementById('file-search-page').textContent = '';
  document.getElementById('file-search-action-status').textContent = '';
  const status = document.getElementById('file-search-status');
  status.textContent = uiText('search_running', '검색 중…');
  try {
    const result = await pywebview.api.start_file_search(root, options);
    if (result.error) throw new Error(result.error);
    fileSearchId = result.search_id;
    setFileSearchBusy(true);
    await showFileSearchPage(0, 'preview');
  } catch (error) {
    status.textContent = uiText('search_error', '검색 실패 · {detail}', { detail: error.message || error });
    setFileSearchBusy(false);
  }
}

async function filterFileSearch() {
  if (fileSearchBusy || !fileSearchCanFilter || !fileSearchId) return;
  const { root, options } = readFileSearchOptions();
  const request = ++fileSearchPageRequest;
  const status = document.getElementById('file-search-status');
  const previousStatus = status.textContent;
  fileSearchFilterBusy = true;
  setFileSearchBusy(true);
  status.textContent = uiText('search_filtering', '결과 내 검색 중…');
  try {
    const result = await pywebview.api.filter_file_search(fileSearchId, root, options);
    if (request !== fileSearchPageRequest) return;
    if (result.invalidated) {
      invalidateFileSearchFilter();
      return;
    }
    if (result.error) throw new Error(result.error);
    fileSearchFilteredId = result.filtered_id;
    document.getElementById('file-search-action-status').textContent = '';
    renderFileSearchPage(result, fileSearchFilteredId);
  } catch (error) {
    if (request === fileSearchPageRequest) {
      status.textContent = previousStatus;
      document.getElementById('file-search-action-status').textContent = uiText(
        'search_filter_error', '결과 내 검색 실패 · {detail}', { detail: error.message || error });
    }
  } finally {
    fileSearchFilterBusy = false;
    setFileSearchBusy(false);
  }
}

async function cancelFileSearch() {
  if (!fileSearchBusy || !fileSearchId) return;
  const button = document.getElementById('file-search-cancel');
  button.disabled = true;
  const searchId = fileSearchId;
  try {
    const result = await pywebview.api.cancel_file_search(searchId);
    if (result.error) throw new Error(result.error);
  } catch (error) {
    if (searchId !== fileSearchId) return;
    button.disabled = !fileSearchBusy;
    document.getElementById('file-search-action-status').textContent = uiText("web_065", "취소 요청 실패 · {p1}", { p1: (error.message || error) });
  }
}

async function showFileSearchPage(page, waitFor = '') {
  const searchId = fileSearchFilteredId || fileSearchId;
  const request = ++fileSearchPageRequest;
  const status = document.getElementById('file-search-status');
  const tbody = document.getElementById('file-search-rows');
  try {
    const result = await pywebview.api.get_file_search(searchId, page, waitFor);
    if (request !== fileSearchPageRequest) return;
    if (result.invalidated) {
      invalidateFileSearchFilter();
      return;
    }
    if (result.error) throw new Error(result.error);
    if (result.status === 'running' || result.status === 'cancelling') {
      if (result.status === 'cancelling') {
        tbody.replaceChildren();
        status.textContent = uiText('search_cancelling', '검색 취소 처리 중…');
      } else if (result.preview_rows) {
        status.textContent = uiText('search_preview', '검색 중 · 먼저 확인한 항목');
        for (const item of result.preview_rows) {
          const row = tbody.insertRow();
          for (const value of [item.name, item.path, `${BigInt(item.size_bytes).toLocaleString('ko-KR')} B`, '—', '—', '—']) {
            const cell = row.insertCell();
            cell.textContent = value;
            cell.style.overflowWrap = 'anywhere';
          }
        }
      }
      const nextWait = result.preview_rows || result.status === 'cancelling' ? 'finish' : waitFor || 'preview';
      void showFileSearchPage(page, nextWait);
      return;
    }
    renderFileSearchPage(result, searchId);
    setFileSearchBusy(false);
  } catch (error) {
    if (request !== fileSearchPageRequest) return;
    if (waitFor) tbody.replaceChildren();
    setFileSearchBusy(false);
    status.textContent = uiText("web_066", "검색 결과 조회 실패 · {p1}", { p1: (error.message || error) });
  }
}

function renderFileSearchPage(result, searchId) {
  const status = document.getElementById('file-search-status');
  const tbody = document.getElementById('file-search-rows');
  if (!result.filtered_id) fileSearchCanFilter = result.can_filter && !fileSearchFilterInvalidated;
  const labels = { completed: '검색 완료', cancelled: '검색 취소', partial: '부분 완료', failed: '검색 실패' };
  const label = result.filtered_id ? uiText('search_filter_completed', '결과 내 검색 완료')
    : uiText('search_' + result.status, labels[result.status]);
  const protectionLabel = result.filtered_id ? uiText('search_previous_protected', '이전 검색 보호 제외')
    : uiText('search_protected', '보호 제외');
  status.textContent = uiText('search_summary',
    '{label} · 결과 {count}개 · 총 {bytes} B · {protectionLabel} {protected}건 · 오류 {errors}건', {
      label, protectionLabel, count: result.count.toLocaleString('ko-KR'),
      bytes: BigInt(result.total_bytes).toLocaleString('ko-KR'), protected: result.protected_count, errors: result.error_count,
    });
  const rowActions = [['open', uiText('search_open', '열기')], ['reveal', uiText('search_reveal', '위치 확인')]];
  const errors = document.getElementById('file-search-errors');
  errors.replaceChildren();
  errors.hidden = !result.errors.length;
  for (const [path, reason] of result.errors) {
    const item = document.createElement('li');
    item.textContent = `${path} · ${reason}`;
    errors.append(item);
  }
  tbody.replaceChildren();
  for (const item of result.rows) {
    const row = tbody.insertRow();
    for (const value of [item.name, item.path, `${BigInt(item.size_bytes).toLocaleString('ko-KR')} B`, item.created, item.modified]) {
      const cell = row.insertCell();
      cell.textContent = value;
      cell.style.overflowWrap = 'anywhere';
    }
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = fileSearchSelected.has(item.selection_id);
    checkbox.setAttribute('aria-label', uiText('search_select_file', '{name} 선택', { name: item.name }));
    checkbox.onchange = () => {
      if (searchId !== (fileSearchFilteredId || fileSearchId)) return;
      if (checkbox.checked) fileSearchSelected.add(item.selection_id);
      else fileSearchSelected.delete(item.selection_id);
      syncSearchToolTransfer();
    };
    row.cells[0].prepend(checkbox, ' ');
    const actions = row.insertCell();
    for (const [action, label] of rowActions) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn btn-outline btn-sm';
      button.textContent = label;
      button.onclick = () => openFileSearchResult(searchId, item.id, action);
      actions.append(button, ' ');
    }
    actions.append(
      listingButton(uiText("web_067", "경로 복사"), button => runListingAction(button, 'search', searchId, 'copy', [item.id])),
      ' ',
      listingButton(uiText("web_068", "상위 폴더"), button => result.filtered_id
        ? openFileSearchResult(searchId, item.id, 'parent')
        : runListingAction(button, 'search', searchId, 'parent', [item.id])),
    );
  }
  if (!result.count && result.status === 'completed') {
    const cell = tbody.insertRow().insertCell();
    cell.colSpan = 6;
    cell.textContent = uiText('search_no_matches', '조건에 맞는 파일이 없습니다.');
  }
  const prev = document.getElementById('file-search-prev');
  const next = document.getElementById('file-search-next');
  prev.disabled = result.page === 0;
  next.disabled = result.page + 1 >= result.pages;
  prev.onclick = () => { if (!fileSearchBusy) void showFileSearchPage(result.page - 1); };
  next.onclick = () => { if (!fileSearchBusy) void showFileSearchPage(result.page + 1); };
  document.getElementById('file-search-page').textContent = result.count ? `${result.page + 1} / ${result.pages}` : '';
}

async function openFileSearchResult(searchId, index, action) {
  if (fileSearchBusy) return;
  const status = document.getElementById('file-search-action-status');
  try {
    const result = await pywebview.api.open_file_search_result(searchId, index, action);
    if (searchId !== (fileSearchFilteredId || fileSearchId)) return;
    if (!result.success) throw new Error(result.error || uiText("web_detail_169", "파일에 접근할 수 없습니다."));
    status.textContent = action === 'open' ? uiText("web_069", "파일 열기를 요청했습니다.") : uiText("web_070", "탐색기에 위치 확인을 요청했습니다.");
  } catch (error) {
    if (searchId === (fileSearchFilteredId || fileSearchId)) status.textContent = error.message || String(error);
  }
}

function syncSearchToolTransfer() {
  const panel = document.getElementById('search-tool-transfer');
  panel.hidden = typeof window.pywebview?.api?.prepare_search_tool_inputs !== 'function';
  document.getElementById('search-tool-send').disabled = fileSearchBusy || !fileSearchId ||
    !fileSearchSelected.size || !!(fileSearchFilteredId && fileSearchFilterInvalidated);
  document.getElementById('search-tool-clear').disabled = fileSearchBusy || !fileSearchSelected.size;
  document.getElementById('search-tool-selected').textContent = uiText(
    'search_tool_selected', '선택 {count}개 · 모든 페이지와 필터 포함', { count: fileSearchSelected.size });
}

function clearSearchToolSelection() {
  fileSearchSelected.clear();
  for (const checkbox of document.querySelectorAll('#file-search-rows input[type="checkbox"]')) checkbox.checked = false;
  syncSearchToolTransfer();
}

async function confirmSearchToolTransfer() {
  const status = document.getElementById('file-search-action-status');
  function report(error) {
    status.textContent = uiText('search_tool_error_' + error, uiText('search_tool_error_io', '파일을 전달할 수 없습니다.'));
  }
  if (pdfMergeBusy) return report('busy');
  if (document.getElementById('search-tool-send').disabled) return;
  const selector = document.getElementById('search-tool-target');
  const target = selector.value;
  const searchId = fileSearchId;
  const viewId = fileSearchFilteredId || searchId;
  const ids = [...fileSearchSelected];
  const lists = { pdf: pdfMergeInputs, 'pdf-photo': pdfPhotoInputs, stitch: stitchInputs, privacy: privacyInputs,
    'photo-rotate': photoRotationInputs, 'photo-crop': photoCropInputs, 'photo-watermark': photoWatermarkInputs,
    'file-health': fileHealthPaths };
  const list = lists[target];
  const source = list ? null : document.getElementById(target + '-source');
  const existing = list ? [...list] : source.value ? [source.value] : [];
  const dialog = document.getElementById('search-tool-confirm');
  const card = target === 'pdf' ? 'pdf-merge-card' : target + '-card';
  document.getElementById('search-tool-dialog-note').textContent = uiText(
    'search_tool_confirm', '{tool}에 선택 {count}개 전달을 확인하세요. 현재 입력 {existing}개입니다. 작업은 실행되지 않습니다.',
    { tool: selector.selectedOptions[0].textContent, count: ids.length, existing: existing.length });
  const add = document.getElementById('search-tool-add');
  add.hidden = !existing.length;
  add.disabled = !list;
  document.getElementById('search-tool-replace').textContent = existing.length
    ? uiText('search_tool_replace', '입력 목록 교체') : uiText('search_tool_send', '전달');
  dialog.returnValue = '';
  const action = await new Promise(resolve => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue), { once: true });
    dialog.showModal();
  });
  if (!['add', 'replace'].includes(action)) return report('cancelled');
  if (pdfMergeBusy) return report('busy');
  if (fileSearchBusy || searchId !== fileSearchId || viewId !== (fileSearchFilteredId || fileSearchId)) return report('expired');

  pdfMergeBusy = true;
  renderPdfMergeInputs();
  document.getElementById('search-tool-send').disabled = true;
  try {
    const result = await pywebview.api.prepare_search_tool_inputs(searchId, viewId, ids, target, existing, action);
    if (fileSearchBusy || searchId !== fileSearchId || viewId !== (fileSearchFilteredId || fileSearchId) ||
        (fileSearchFilteredId && fileSearchFilterInvalidated)) return report('expired');
    const entries = Object.entries(result.excluded || {});
    const summary = uiText('search_tool_result', '전달 {sent}개 · 제외 {excluded}개', {
      sent: result.transferred || 0,
      excluded: entries.reduce((total, [, count]) => total + count, 0),
    });
    const details = entries.map(([reason, count]) => uiText('search_tool_reason_count', '{reason} {count}개', {
      reason: uiText('search_tool_reason_' + reason, uiText('search_tool_reason_io', '읽기 오류')), count,
    }));
    if (result.error) {
      report(result.error);
      if ('transferred' in result) status.textContent = [status.textContent, summary, ...details].join(' · ');
      if (result.error === 'minimum') {
        status.textContent += ' · ' + uiText('search_tool_minimum', '최소 입력 {count}개', { count: result.minimum });
      }
      return;
    }
    if (list) list.splice(0, list.length, ...result.paths);
    else source.value = result.paths[0];
    if (target === 'pdf-split') resetPdfSplitPreview();
    if (target === 'pdf-edit') resetPdfEditPreview();
    if (target === 'pdf-reorder') resetPdfOrderSource();
    if (target === 'pdf-compress') resetPdfCompressionResult();
    if (target === 'pdf-render') resetPdfImagePreview();
    if (target === 'pdf-password') resetPdfPassword();
    if (target === 'pdf-text') resetPdfText();
    if (target === 'text-encoding') resetTextEncoding();
    if (target === 'file-health') {
      if (action === 'replace') fileHealthFolder = '';
      resetFileHealthResults();
    }
    if (target === 'stitch') resetStitchPreview();
    if (target === 'privacy') resetPrivacyResult();
    if (target === 'photo-rotate') resetPhotoRotation();
    if (target === 'photo-crop') resetPhotoCrop();
    if (target === 'photo-watermark') resetPhotoWatermark();
    const message = [summary, ...details].join(' · ');
    status.textContent = message;
    quickNav(target.startsWith('pdf') ? 'pdf' : 'tools');
    if (!target.startsWith('pdf')) switchToolsSubtab(
      { 'text-encoding': 'encoding', 'file-health': 'health' }[target] || 'converter');
    showPdfJobControls(card);
    pdfMergeStatus(message);
    document.getElementById(card).scrollIntoView({ block: 'start' });
  } catch {
    report('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
    syncSearchToolTransfer();
  }
}

let cleanerScanGeneration = 0;
let folderTreemapRequest = 0;

function clearFolderTreemap(message) {
  folderTreemapRequest++;
  delete document.getElementById('folder-treemap').dataset.path;
  document.getElementById('folder-treemap-status').textContent = message;
  document.getElementById('folder-treemap-content').hidden = true;
  document.getElementById('folder-treemap-plot').replaceChildren();
}

function folderTreemapSize(node) {
  if (!node.incomplete) return `${node.bytes.toLocaleString('ko-KR')} B`;
  return node.bytes ? uiText("web_detail_172", "확인된 용량 {p1} B · 일부 집계", { p1: (node.bytes.toLocaleString('ko-KR')) }) : uiText("web_detail_173", "용량 미확인");
}

function folderTreemapLayout(nodes, width, height, create) {
  function partition(entries, total, x, y, w, h) {
    if (entries.length === 1) {
      create(entries[0], x, y, w, h);
      return;
    }
    let count = 1;
    let first = entries[0].bytes;
    while (count < entries.length - 1 && first + entries[count].bytes / 2 < total / 2) {
      first += entries[count++].bytes;
    }
    const ratio = first / total;
    const splitWide = w * width >= h * height;
    const frontWidth = splitWide ? w * ratio : w;
    const frontHeight = splitWide ? h : h * ratio;
    partition(entries.slice(0, count), first, x, y, frontWidth, frontHeight);
    partition(entries.slice(count), total - first, splitWide ? x + frontWidth : x,
      splitWide ? y : y + frontHeight, splitWide ? w - frontWidth : w, splitWide ? h : h - frontHeight);
  }
  if (nodes.length) partition(nodes, nodes.reduce((sum, node) => sum + node.bytes, 0), 0, 0, 100, 100);
}

async function loadFolderTreemap(path = '', scanId = '') {
  if (!isApiReady() || document.getElementById('btn-cleaner-scan').disabled) return;
  clearFolderTreemap(uiText("web_detail_174", "폴더 용량을 불러오는 중입니다."));
  const request = folderTreemapRequest;
  const current = () => request === folderTreemapRequest;
  try {
    const data = await pywebview.api.get_folder_treemap(path, scanId);
    if (!current()) return;
    if (!data.available) {
      clearFolderTreemap(uiText("web_detail_175", "현재 분석에서 표시할 폴더가 없습니다."));
      return;
    }
    document.getElementById('folder-treemap').dataset.path = data.folder.path;
    const status = document.getElementById('folder-treemap-status');
    const up = document.getElementById('folder-treemap-up');
    const down = document.getElementById('folder-treemap-down');
    const open = document.getElementById('folder-treemap-open');
    const plot = document.getElementById('folder-treemap-plot');
    const extra = document.getElementById('folder-treemap-extra');
    status.textContent = `${data.folder.path} · ${folderTreemapSize(data.folder)}`;
    up.disabled = !data.parent;
    up.onclick = () => loadFolderTreemap(data.parent, data.scan_id);
    document.getElementById('folder-treemap-direct').textContent =
      uiText("web_071", "직접 포함 파일 · {p1}", { p1: (folderTreemapSize(data.blocks.find((node) => node.kind === 'direct'))) });

    const secondary = [...data.other, ...data.unmapped];
    extra.replaceChildren(new Option(uiText("web_detail_177", "하위 폴더 선택"), ''));
    secondary.forEach((node, index) => {
      extra.add(new Option(`${node.label} · ${folderTreemapSize(node)}`, index));
    });
    document.getElementById('folder-treemap-extra-label').hidden = !secondary.length;
    extra.onchange = () => select(extra.value === '' ? data.folder : secondary[Number(extra.value)]);

    function select(node, button) {
      plot.querySelectorAll('button').forEach((block) => block.setAttribute('aria-pressed', String(block === button)));
      if (button) extra.value = '';
      const ratio = node.incomplete && !node.bytes ? uiText("web_detail_178", "비율 미확인") : data.folder.bytes
        ? uiText("web_detail_179", "확인된 용량의 {p1}%", { p1: ((node.bytes / data.folder.bytes * 100).toFixed(2)) }) : uiText("web_detail_180", "비교할 용량 없음");
      document.getElementById('folder-treemap-selection').textContent =
        [node.path || node.label, folderTreemapSize(node), ratio, node.protection_reason].filter(Boolean).join(' · ');
      down.disabled = !node.path || node.path === data.folder.path;
      down.onclick = () => loadFolderTreemap(node.path, data.scan_id);
      open.disabled = !node.path;
      open.onclick = async () => {
        try {
          const result = await pywebview.api.reveal_treemap_folder(node.path, data.scan_id);
          if (current() && !result.success) alert(result.error);
        } catch {
          if (current()) alert(uiText("web_072", "탐색기에서 폴더를 열 수 없습니다."));
        }
      };
    }

    document.getElementById('folder-treemap-content').hidden = false;
    const nodes = data.blocks.filter((node) => node.bytes > 0).sort((a, b) => b.bytes - a.bytes);
    plot.hidden = !nodes.length;
    const colors = ['#245db2', '#13766e', '#793c9f', '#955019', '#9c3755', '#50712c'];
    folderTreemapLayout(nodes, plot.clientWidth, plot.clientHeight, (node, x, y, width, height) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'folder-treemap-block';
      button.title = `${node.label} · ${folderTreemapSize(node)}`;
      Object.assign(button.style, { left: `${x}%`, top: `${y}%`, width: `${width}%`, height: `${height}%`,
        backgroundColor: colors[plot.childElementCount % colors.length] });
      const label = document.createElement('span');
      label.textContent = node.label;
      button.append(label);
      button.onclick = () => select(node, button);
      plot.append(button);
    });
    select(data.folder);
  } catch {
    if (current()) clearFolderTreemap(uiText("web_detail_182", "폴더 용량을 불러올 수 없습니다."));
  }
}

function clearExtensionUsage(message) {
  document.getElementById('extension-usage-data').hidden = true;
  document.getElementById('extension-usage-rows').replaceChildren();
  document.getElementById('extension-usage-status').textContent = message;
}

async function refreshExtensionUsage() {
  if (!isApiReady() || document.getElementById('btn-cleaner-scan').disabled) return;
  const generation = cleanerScanGeneration;
  try {
    const result = await pywebview.api.get_extension_usage();
    if (generation !== cleanerScanGeneration) return;
    if (!result.available) {
      clearExtensionUsage(uiText("web_detail_183", "완료된 검사 결과가 없습니다."));
      return;
    }
    const format = (number) => number.toLocaleString('ko-KR');
    const colors = ['#37c6e8', '#9f7dff', '#4ec99c', '#ffba6b', '#f47fa3', '#65a6ff', '#a1b3ce', '#84c86b'];
    const rows = document.getElementById('extension-usage-rows');
    rows.replaceChildren();
    for (const entry of result.rows) {
      const ratio = result.total_bytes ? entry.bytes / result.total_bytes * 100 : 0;
      const row = rows.insertRow();
      for (const value of [entry.label, `${format(entry.bytes)} B`, format(entry.files), `${ratio.toFixed(2)}%`]) {
        row.insertCell().textContent = value;
      }
    }
    const legend = document.getElementById('extension-usage-legend');
    legend.replaceChildren();
    let offset = 0;
    const stops = [];
    result.types.forEach((entry, index) => {
      const color = colors[index];
      const ratio = result.total_bytes ? entry.bytes / result.total_bytes * 100 : 0;
      const item = document.createElement('li');
      item.textContent = uiText("web_073", "{p1} · {p2} B · {p3}개 · {p4}%", { p1: (entry.label), p2: (format(entry.bytes)), p3: (format(entry.files)), p4: (ratio.toFixed(2)) });
      item.style.borderLeft = `5px solid ${color}`;
      legend.append(item);
      if (ratio > 0) stops.push(`${color} ${offset}% ${Math.min(100, offset + ratio)}%`);
      offset += ratio;
    });
    const chart = document.getElementById('extension-usage-chart');
    chart.hidden = stops.length === 0;
    chart.style.background = stops.length ? `conic-gradient(${stops.join(', ')})` : '';
    const sizeNote = result.total_bytes ? '' : uiText("web_detail_185", " · 용량 비율을 그릴 데이터가 없습니다.");
    document.getElementById('extension-usage-status').textContent =
      uiText("web_074", "{p1} · 분석 용량 {p2} B · {p3}개 파일{p4}", { p1: (result.root), p2: (format(result.total_bytes)), p3: (format(result.total_files)), p4: (sizeNote) });
    document.getElementById('extension-usage-data').hidden = result.total_files === 0;
  } catch {
    if (generation === cleanerScanGeneration) clearExtensionUsage(uiText("web_detail_187", "용량 통계를 불러올 수 없습니다."));
  }
}

function startCleanerScan() {
  if (recycleBusy) return;
  if (!ensureApiReady(uiText("web_075", "디스크·파일 정리"))) return;
  const folder = document.getElementById('cleaner-path').value.trim();
  if (!folder) return alert(uiText("web_076", "검사할 폴더를 지정하세요."));
  if (document.getElementById('btn-cleaner-scan').disabled) return;
  const generation = ++cleanerScanGeneration;
  recyclePreviews.delete('cleaner');
  clearExtensionUsage(uiText("web_detail_190", "분석 중입니다."));
  clearFolderTreemap(uiText("web_detail_191", "분석 중입니다."));

  cleanerScanPerformed = false;
  cleanerSelectedPaths.clear();
  closeCleanerDetailPanel();
  document.getElementById('btn-cleaner-scan').disabled = true;
  document.getElementById('btn-cleaner-cancel').disabled = false;
  document.getElementById('cleaner-progress-box').style.display = 'block';
  document.getElementById('cleaner-stage-lbl').innerText = uiText("web_077", "● 파일 분석 준비 중...");
  document.getElementById('cleaner-stats-lbl').innerText = uiText("web_078", "파일: 0개 | 후보: 0개 (0 B)");
  document.getElementById('cleaner-path-lbl').innerText = uiText("web_079", "경로: {p1}", { p1: (folder) });
  setScanMeter(document.getElementById('cleaner-progress-bar'), 'indeterminate');
  setGlobalStatus(uiText("web_detail_195", "정밀 파일 검사 진행 중…"), 'working');
  lastTop20Data = null;

  pywebview.api.start_scan(folder).then(() => {
    cleanerTimer = setInterval(() => pollCleanerProgress(generation), 350);
  });
}

function cancelCleanerScan() {
  pywebview.api.cancel_scan().then(() => {
    setGlobalStatus(uiText("web_detail_196", "취소 처리 중…"), 'warning');
    document.getElementById('cleaner-stage-lbl').innerText = uiText("web_080", "🛑 취소 요청 전달됨 (작업 정리 중...)");
  });
}

function pollCleanerProgress(generation = cleanerScanGeneration) {
  pywebview.api.get_scan_progress().then((prog) => {
    if (generation !== cleanerScanGeneration || cleanerTimer === null) return;
    if (prog.busy) {
      document.getElementById('cleaner-stage-lbl').innerText = prog.stage || uiText("web_081", "● 파일 정밀 분석 진행 중...");
      document.getElementById('cleaner-stats-lbl').innerText = uiText("web_082", "파일: {p1}개 | 후보: {p2}개 ({p3})", { p1: (prog.files), p2: (prog.candidates), p3: (prog.bytes) });
      document.getElementById('cleaner-path-lbl').innerText = uiText("web_083", "경로: {p1}", { p1: (prog.current_path) });
    } else {
      clearInterval(cleanerTimer);
      cleanerTimer = null;
      cleanerScanPerformed = true;
      document.getElementById('btn-cleaner-scan').disabled = false;
      document.getElementById('btn-cleaner-cancel').disabled = true;
      setScanMeter(document.getElementById('cleaner-progress-bar'),
        prog.error ? 'error' : prog.cancelled ? 'cancelled' : 'complete',
        prog.error || prog.cancelled ? null : 100);
      if (prog.error || prog.cancelled) {
        clearFolderTreemap(prog.error ? uiText("web_detail_201", "검사 오류로 트리맵을 표시할 수 없습니다.") : uiText("web_detail_202", "검사가 취소되었습니다."));
      } else if (document.getElementById('folder-treemap').open) {
        loadFolderTreemap();
      } else {
        clearFolderTreemap(uiText("web_detail_203", "검사가 완료되었습니다."));
      }
      if (prog.error || prog.cancelled) {
        clearExtensionUsage(prog.error ? uiText("web_detail_204", "검사 오류로 통계를 표시할 수 없습니다.") : uiText("web_detail_205", "검사가 취소되었습니다."));
      } else if (document.getElementById('extension-usage').open) {
        refreshExtensionUsage();
      } else {
        clearExtensionUsage(uiText("web_detail_206", "검사가 완료되었습니다."));
      }
      if (prog.error) {
        setGlobalStatus(uiText("web_detail_207", "검사 오류"), 'error');
        document.getElementById('cleaner-stage-lbl').innerText = uiText("web_084", "오류: {p1}", { p1: (prog.error) });
        alert(uiText("web_085", "검사 중 오류가 발생했습니다:\n{p1}", { p1: (prog.error) }));
      } else if (prog.cancelled) {
        setGlobalStatus(uiText("web_detail_210", "검사 취소됨"), 'warning');
        document.getElementById('cleaner-stage-lbl').innerText = uiText("web_086", "🛑 검사 취소됨");
        document.getElementById('cleaner-stats-lbl').innerText = uiText("web_087", "총 탐색: {p1}개 파일 | 작업이 사용자에 의해 중단되었습니다.", { p1: (prog.files) });
      } else {
        setGlobalStatus(uiText("web_detail_213", "✅ 검사 완료"), 'success', 4000);
        document.getElementById('cleaner-stage-lbl').innerText = uiText("web_088", "✅ 검사 완료");
        document.getElementById('cleaner-stats-lbl').innerText = uiText("web_089", "총 탐색: {p1}개 파일 ({p2}개 폴더) | 정리 후보: {p3}개 ({p4})", { p1: (prog.files), p2: (prog.dirs), p3: (prog.candidates), p4: (prog.bytes) });
      }

      // Load results
      pywebview.api.get_scan_results().then((res) => {
        if (generation !== cleanerScanGeneration) return;
        cleanerScanResults = res;
        allCleanerCandidates = res.candidates || [];
        cleanerSelectedPaths.clear();

        // Safe items are pre-selected by default
        allCleanerCandidates.forEach((c) => {
          if (c.safety === 'SAFE') cleanerSelectedPaths.add(c.path);
        });

        document.getElementById('c-card-safe').innerText = res.safe_size;
        document.getElementById('c-card-safe-cnt').innerText = uiText("web_090", "{p1}개 파일", { p1: (res.safe_count) });
        document.getElementById('c-card-review').innerText = res.review_size;
        document.getElementById('c-card-review-cnt').innerText = uiText("web_091", "{p1}개 파일", { p1: (res.review_count) });
        document.getElementById('c-card-large').innerText = res.analysis_size;
        document.getElementById('c-card-large-cnt').innerText = uiText("web_092", "{p1}개 파일 (정리 비권장·단순 점유)", { p1: (res.analysis_count) });
        document.getElementById('c-card-protected').innerText = res.protected_size;
        document.getElementById('c-card-protected-cnt').innerText = uiText("web_093", "{p1}개 파일 (코드 및 OS 보호)", { p1: (res.protected_count || 0) });
        document.getElementById('dash-protected-size').textContent = res.protected_size || '0 B';
        document.getElementById('dash-protected-count').textContent = uiText("web_094", "{p1}개 보호 항목", { p1: (res.protected_count || 0) });

        const cleanableCnt = res.cleanable_count != null ? res.cleanable_count : (res.safe_count + res.review_count);
        const cleanableSz = res.cleanable_size || res.safe_size;
        document.getElementById('cleaner-stats-lbl').innerText = uiText("web_095", "총 탐색: {p1}개 파일 ({p2}개 폴더) | 정리 권장 후보: {p3}개 ({p4}) | 대용량 단순 점유: {p5}개", { p1: (prog.files), p2: (prog.dirs), p3: (cleanableCnt), p4: (cleanableSz), p5: (res.analysis_count) });

        cleanerCurrentPage = 0;
        updateCleanerCardHighlights();
        renderCleanerTable();
        refreshDashboardSummary();
      });
    }
  });
}

function getFilteredCleanerCandidates() {
  const filterVal = document.getElementById('c-filter-select')?.value || 'ALL';
  if (filterVal === 'SAFE') {
    return allCleanerCandidates.filter((c) => c.status_v2 === '안전 정리 가능' || c.safety === 'SAFE' || c.safety === '자동 정리 확정');
  } else if (filterVal === 'REVIEW') {
    return allCleanerCandidates.filter((c) => c.status_v2 === '사용자 검토 필요' || c.safety === 'REVIEW' || c.safety === '판단 불확실');
  } else if (filterVal === 'ANALYSIS') {
    return allCleanerCandidates.filter((c) => c.status_v2 === '추가 분석 필요' || c.status_v2 === '대용량 점유' || c.safety === 'ANALYSIS');
  } else if (filterVal === 'PROTECTED') {
    return allCleanerCandidates.filter((c) => c.status_v2 === '보호 파일' || c.safety === 'PROTECTED' || c.safety === '삭제 보호' || c.is_cloud_sync);
  } else if (filterVal === 'TEMPORARY') {
    return allCleanerCandidates.filter((c) => c.is_temporary_or_remnant);
  }
  return allCleanerCandidates;
}

function renderCleanerTable() {
  const tbody = document.getElementById('c-tbody');
  tbody.innerHTML = '';

  const filterVal = document.getElementById('c-filter-select').value;
  const filtered = getFilteredCleanerCandidates();

  let totalDesc = uiText("web_detail_230", "(총 {p1}개)", { p1: (filtered.length.toLocaleString()) });
  const totalLbl = document.getElementById('c-list-total-lbl');
  if (totalLbl) {
    totalLbl.innerText = totalDesc;
    if (cleanerScanResults) {
      totalLbl.title = uiText("web_096", "전체 {p1}개 (정리 가능: {p2}개 / 대용량 점유: {p3}개 / 보호: {p4}개)", { p1: (filtered.length.toLocaleString()), p2: ((cleanerScanResults.cleanable_count ?? 0).toLocaleString()), p3: (cleanerScanResults.analysis_count.toLocaleString()), p4: (cleanerScanResults.protected_count.toLocaleString()) });
    }
  }

  const totalPages = Math.max(1, Math.ceil(filtered.length / cleanerPageSize));
  cleanerCurrentPage = Math.max(0, Math.min(cleanerCurrentPage, totalPages - 1));

  document.getElementById('c-page-lbl').innerText = `${cleanerCurrentPage + 1} / ${totalPages}`;
  document.getElementById('c-btn-prev').disabled = cleanerCurrentPage === 0;
  document.getElementById('c-btn-next').disabled = cleanerCurrentPage >= totalPages - 1;

  const start = cleanerCurrentPage * cleanerPageSize;
  const pageSlice = filtered.slice(start, start + cleanerPageSize);

  if (pageSlice.length === 0) {
    let emptyMsg = uiText("web_detail_232", "표시할 항목이 없습니다.");
    if (!cleanerScanPerformed) {
      emptyMsg = uiText("web_detail_233", "검사가 아직 수행되지 않았습니다. 상단의 [🔍 파일 검사 시작]을 눌러 검사를 진행하세요.");
    } else if (allCleanerCandidates.length === 0) {
      emptyMsg = uiText("web_detail_234", "정리 대상 파일이 없습니다. (현재 폴더는 소스코드/Git 리포지토리 또는 보호 정책에 의해 모든 파일이 안전하게 보호되고 있습니다.)");
    } else if (filterVal === 'SAFE') {
      emptyMsg = uiText("web_detail_235", "안전 정리 대상 파일이 없습니다. (시스템 임시 파일 및 캐시가 깨끗한 상태입니다)");
    } else if (filterVal === 'REVIEW') {
      emptyMsg = uiText("web_detail_236", "검토 대상 파일(중복 사본, 대용량 백업 등)이 없습니다.");
    } else if (filterVal === 'ANALYSIS') {
      emptyMsg = uiText("web_detail_237", "대용량 점유 또는 추가 분석이 필요한 파일이 없습니다.");
    } else if (filterVal === 'PROTECTED') {
      emptyMsg = uiText("web_detail_238", "보호 대상 파일(OS 시스템 파일, 소스코드, OneDrive 동기화 파일 등)이 목록에 없습니다.");
    }
    tbody.innerHTML = `<tr><td colspan="5" style="text-align: center; color: var(--text-muted); padding: 30px;">${emptyMsg}</td></tr>`;
    updateCleanerRecycleButton();
    return;
  }

  pageSlice.forEach((item) => {
    const tr = document.createElement('tr');
    tr.style.cursor = 'pointer';
    const isCloud = Boolean(item.is_cloud_sync);
    const isProtected = item.safety === 'PROTECTED' || isCloud || item.status_v2 === '보호 파일';

    let protReason = '';
    if (isCloud) {
      protReason = item.protection_reason || uiText("web_detail_240", "OneDrive/클라우드 동기화 보호 (선택 불가)");
    } else if (isProtected) {
      const lowerPath = (item.path || '').toLowerCase();
      const lowerName = (item.name || '').toLowerCase();
      const lowerRole = (item.role_desc || '').toLowerCase();
      if (lowerName.startsWith('ntuser.dat') || lowerName.startsWith('usrclass.dat') || lowerPath.includes('windows') || lowerPath.includes('system32')) {
        protReason = uiText("web_detail_241", "Windows 시스템 파일 보호 (선택 불가)");
      } else if (lowerRole.includes('의존') || lowerRole.includes('프로그램') || lowerPath.includes('node_modules') || lowerPath.includes('session storage')) {
        protReason = uiText("web_detail_244", "프로그램 런타임/의존성 모듈 보호 (선택 불가)");
      } else {
        protReason = item.recommendation_reason || uiText("web_detail_245", "보호 파일 정책 적용 (선택 불가)");
      }
    }

    const badgeClass = item.safety === 'SAFE' ? 'badge-safe' : item.safety === 'REVIEW' ? 'badge-review' : 'badge-neutral';
    let badgeHtml = `<span class="badge ${badgeClass}">${escapeHtml(item.status_v2)}</span>`;
    if (isProtected) {
      badgeHtml = `<span class="badge badge-neutral" style="color: var(--text-dim);" title="${escapeHtml(protReason)}">🛡️ ${escapeHtml(item.status_v2)}</span>`;
    }

    const isChecked = cleanerSelectedPaths.has(item.path);
    const displayName = item.is_dir ? uiText("web_detail_246", "📁 {p1} (폴더)", { p1: (escapeHtml(item.name)) }) : escapeHtml(item.name);

    tr.innerHTML = `
      <td style="text-align: center;" onclick="event.stopPropagation()" title="${escapeHtml(protReason)}">
        <input type="checkbox" data-path="${escapeHtml(item.path)}" ${isChecked ? 'checked' : ''} ${isProtected ? 'disabled' : ''} title="${escapeHtml(protReason)}" onchange="onCleanerRowCheck(this.dataset.path, this.checked)">
      </td>
      <td>${badgeHtml}</td>
      <td title="${escapeHtml(item.path)}">
        <strong>${displayName}</strong><br>
        <span style="font-size: 11px; color: var(--text-muted);">${escapeHtml(item.path)}</span>
      </td>
      <td style="text-align: right;">${escapeHtml(item.size_str)}</td>
      <td>${escapeHtml(item.recommendation)}</td>
    `;
    tr.onclick = () => showCleanerDetail(item.path);
    tbody.appendChild(tr);
  });

  updateCleanerRecycleButton();
}

function showCleanerDetail(path) {
  const item = allCleanerCandidates.find((c) => c.path === path);
  if (!item) return;

  const panel = document.getElementById('c-detail-panel');
  if (!panel) return;
  const tools = document.getElementById('cleaner-detail-listing-tools');
  if (tools) {
    const resultId = cleanerScanResults?.result_id;
    tools.replaceChildren(
      listingButton(uiText("web_097", "경로 복사"), button => runListingAction(button, 'cleaner', resultId, 'copy', [path])),
      listingButton(uiText("web_098", "상위 폴더"), button => runListingAction(button, 'cleaner', resultId, 'parent', [path])),
    );
  }

  const titlePrefix = item.is_dir ? uiText("web_detail_249", "📁 폴더") : uiText("web_detail_250", "📄 파일");
  document.getElementById('c-detail-title').innerText = uiText("web_099", "{p1} 상세 안전 분석: {p2}", { p1: (titlePrefix), p2: (item.name) });
  document.getElementById('c-detail-role').innerText = item.role_desc || (item.is_dir ? uiText("web_100", "디렉터리") : uiText("web_101", "일반 파일"));
  document.getElementById('c-detail-app').innerText = item.app_hint || uiText("web_102", "시스템 및 공용 데이터");
  document.getElementById('c-detail-reason').innerText = item.recommendation_reason || uiText("web_103", "안전 정리 기준 충족");
  document.getElementById('c-detail-impact').innerText = item.impact_desc || uiText("web_104", "정리 시 휴지통으로 이동되며 필요 시 즉시 복원 가능");

  const cloudTxt = item.is_cloud_sync
    ? `🛡️ ${item.protection_reason || uiText("web_detail_257", "OneDrive/클라우드 동기화 보호 파일 (정리 차단)")}`
    : (item.safety === 'PROTECTED' ? uiText("web_detail_258", "⚪ 시스템 또는 프로젝트 보호 파일 (정리 불가)") : uiText("web_detail_259", "🟢 로컬 파일 (안전 검증 가능)"));
  document.getElementById('c-detail-cloud').innerText = cloudTxt;

  // Determine specific action guide based on classification and role
  let actionGuide = uiText("web_detail_260", "ℹ️ 사용자 검토 필요 (실제 사용 여부 확인 후 직접 정리 여부 결정)");
  const lowerName = (item.name || '').toLowerCase();
  const lowerRole = (item.role_desc || '').toLowerCase();
  const isProtected = item.safety === 'PROTECTED' || item.status_v2 === '보호 파일' || item.is_cloud_sync;

  if (isProtected) {
    actionGuide = uiText("web_detail_262", "⚠️ 보존 필수 (운영체제, 소스코드 또는 클라우드 동기화 핵심 파일로 정리 불가)");
  } else if (lowerRole.includes('프로그램') || lowerRole.includes('의존') || lowerRole.includes('바이너리') || lowerName.endsWith('.dll') || lowerName.endsWith('.sys')) {
    actionGuide = uiText("web_detail_266", "⚠️ 보존 권장 (프로그램 실행 또는 컴파일 의존성 확인 필요)");
  } else if (lowerName.endsWith('.zip') || lowerRole.includes('압축')) {
    actionGuide = uiText("web_detail_268", "🔍 압축 내용 및 원본 중복 확인 필요 (보관 가치 확인 후 수동 판단)");
  } else if (lowerRole.includes('백업') || lowerName.match(/\.(bak|backup|old)$/)) {
    actionGuide = uiText("web_detail_270", "📋 최신 원본과의 대조 및 백업 보존 필요성 확인");
  } else if (item.status_v2 === '안전 정리 가능' || lowerRole.includes('캐시') || lowerRole.includes('임시')) {
    actionGuide = uiText("web_detail_274", "✅ 안전 정리 가능 (프로그램 재실행 시 자동 재생성되거나 만료된 임시 데이터)");
  } else if (item.status_v2 === '추가 분석 필요' || item.status_v2 === '대용량 점유') {
    actionGuide = uiText("web_detail_277", "🔍 추가 분석 필요 (단순 용량 점유 파일로, 보관 필요성을 직접 확인 후 수동 정리)");
  }

  const guideEl = document.getElementById('c-detail-action-guide');
  if (guideEl) {
    guideEl.innerText = actionGuide;
  }

  panel.style.display = 'block';
}

function closeCleanerDetailPanel() {
  const panel = document.getElementById('c-detail-panel');
  if (panel) panel.style.display = 'none';
}

function simulateCleanerDryRun() {
  if (cleanerSelectedPaths.size === 0) {
    return alert(uiText("web_105", "시뮬레이션할 대상 파일을 1개 이상 선택하세요."));
  }

  const paths = Array.from(cleanerSelectedPaths);
  const generation = cleanerScanGeneration;
  const btn = document.getElementById('btn-dry-run-cleaner');
  if (btn) {
    btn.disabled = true;
    btn.innerText = uiText("web_106", "🔍 분석 중...");
  }

  pywebview.api.simulate_recycle_plan(paths).then((res) => {
    if (generation !== cleanerScanGeneration) return;
    rememberRecyclePreview('cleaner', paths, res);
    document.getElementById('dry-run-modal-title').innerText = uiText("web_107", "🔍 디스크 정리 시뮬레이션 결과 (Dry Run)");
    document.getElementById('dry-run-cleanable-cnt').innerText = uiText("web_108", "{p1}개", { p1: (res.reclaimable_count) });
    document.getElementById('dry-run-cleanable-sz').innerText = res.reclaimable_size;
    document.getElementById('dry-run-blocked-cnt').innerText = uiText("web_109", "{p1}개", { p1: (res.blocked_count) });
    document.getElementById('dry-run-saving-sz').innerText = res.reclaimable_size;

    const tbody = document.getElementById('dry-run-tbody');
    tbody.innerHTML = '';

    (res.reclaimable_files || []).forEach((f) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td style="text-align: center;"><span class="badge badge-safe">${escapeHtml(uiText("markup_283_1", "정리 가능"))}</span></td>
        <td title="${escapeHtml(f.path)}"><strong>${escapeHtml(f.name)}</strong></td>
        <td style="text-align: right;">${escapeHtml(f.size_str)}</td>
        <td>${escapeHtml(uiText("markup_283_2", "휴지통 이동 안전 검증 통과"))}</td>
      `;
      tbody.appendChild(tr);
    });

    (res.blocked_files || []).forEach((f) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td style="text-align: center;"><span class="badge badge-danger">${escapeHtml(uiText("markup_284_1", "보호 차단"))}</span></td>
        <td title="${escapeHtml(f.path)}"><strong>${escapeHtml(f.name)}</strong></td>
        <td style="text-align: right;">${escapeHtml(f.size_str)}</td>
        <td style="color: var(--danger);"><strong>${escapeHtml(f.reason)}</strong></td>
      `;
      tbody.appendChild(tr);
    });

    document.getElementById('dry-run-modal').style.display = 'flex';
  }).catch((err) => {
    alert(uiText("web_110", "디스크 정리 시뮬레이션 중 오류가 발생했습니다: {p1}", { p1: (err) }));
  }).finally(() => {
    if (btn) {
      btn.disabled = false;
      btn.innerText = uiText("web_111", "🔍 시뮬레이션 (Dry Run)");
    }
  });
}

function simulateDuplicatesDryRun() {
  if (duplicateSelectedPaths.size === 0) {
    return alert(uiText("web_112", "시뮬레이션할 중복 사본 파일을 선택하세요."));
  }

  const dryBtn = document.getElementById('btn-dry-run-dup');
  if (dryBtn) {
    dryBtn.disabled = true;
    dryBtn.innerText = uiText("web_113", "🔍 분석 중...");
  }

  const paths = Array.from(duplicateSelectedPaths);
  const scanned = duplicatesScanData;
  pywebview.api.simulate_duplicates_cleanup(paths).then((res) => {
    if (scanned !== duplicatesScanData) return;
    if (!res.safe) {
      return alert(uiText("web_114", "[안전 차단]\n{p1}", { p1: (res.error) }));
    }
    rememberRecyclePreview('duplicates', paths, res);

    document.getElementById('dry-run-modal-title').innerText = uiText("web_115", "🔍 완전 중복 사본 정리 시뮬레이션 (Dry Run)");
    document.getElementById('dry-run-cleanable-cnt').innerText = uiText("web_116", "{p1}개", { p1: (res.reclaimable_count.toLocaleString()) });
    document.getElementById('dry-run-cleanable-sz').innerText = res.reclaimable_size;
    document.getElementById('dry-run-blocked-cnt').innerText = uiText("web_117", "{p1}개", { p1: (res.blocked_count.toLocaleString()) });
    document.getElementById('dry-run-saving-sz').innerText = res.reclaimable_size;

    const tbody = document.getElementById('dry-run-tbody');
    tbody.innerHTML = '';

    (res.cleanable_files || []).forEach((f) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td style="text-align: center;"><span class="badge badge-safe">${escapeHtml(uiText("markup_293_1", "사본 정리 가능"))}</span></td>
        <td title="${escapeHtml(f.path)}"><strong>${escapeHtml(f.name)}</strong></td>
        <td style="text-align: right;">${escapeHtml(f.size_str)}</td>
        <td>${escapeHtml(uiText("markup_293_2", "최소 1개 원본 보존 확인 완료"))}</td>
      `;
      tbody.appendChild(tr);
    });

    if (res.has_more) {
      const remaining = res.reclaimable_count - (res.cleanable_files || []).length;
      const trMore = document.createElement('tr');
      trMore.innerHTML = `
        <td colspan="4" style="text-align: center; color: var(--text-muted); font-weight: 600; padding: 12px; background: var(--surface-inset);">
          ${escapeHtml(uiText('duplicate_preview_more', '... 외 {remaining}개 사본 항목 정상 시뮬레이션 통과 (전체 총 {count}개 사본, 휴지통 이동 대상 용량 {size})', {
            remaining: remaining.toLocaleString(), count: res.reclaimable_count.toLocaleString(), size: res.reclaimable_size,
          }))}
        </td>
      `;
      tbody.appendChild(trMore);
    }

    (res.blocked_files || []).forEach((f) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td style="text-align: center;"><span class="badge badge-danger">${escapeHtml(uiText("markup_295_1", "보호 차단"))}</span></td>
        <td title="${escapeHtml(f.path)}"><strong>${escapeHtml(f.name)}</strong></td>
        <td style="text-align: right;">-</td>
        <td style="color: var(--danger);"><strong>${escapeHtml(f.reason)}</strong></td>
      `;
      tbody.appendChild(tr);
    });

    document.getElementById('dry-run-modal').style.display = 'flex';
  }).catch((err) => {
    alert(uiText("web_118", "중복 정리 시뮬레이션 중 오류가 발생했습니다: {p1}", { p1: (err) }));
  }).finally(() => {
    if (dryBtn) {
      dryBtn.disabled = false;
      dryBtn.innerText = uiText("web_119", "🔍 정리 시뮬레이션");
    }
  });
}

function closeDryRunModal() {
  const modal = document.getElementById('dry-run-modal');
  if (modal) modal.style.display = 'none';
}

function onCleanerRowCheck(path, checked) {
  if (checked) {
    cleanerSelectedPaths.add(path);
  } else {
    cleanerSelectedPaths.delete(path);
  }
  updateCleanerRecycleButton();
}

function onCleanerHeaderCheck(cb) {
  const filtered = getFilteredCleanerCandidates();
  const start = cleanerCurrentPage * cleanerPageSize;
  const pageSlice = filtered.slice(start, start + cleanerPageSize);

  pageSlice.forEach((item) => {
    const isProtected = item.is_cloud_sync || item.safety === 'PROTECTED' || item.status_v2 === '보호 파일';
    if (!isProtected) {
      if (cb.checked) cleanerSelectedPaths.add(item.path);
      else cleanerSelectedPaths.delete(item.path);
    }
  });
  renderCleanerTable();
}

function toggleSelectAllCleaner() {
  const filtered = getFilteredCleanerCandidates();
  const selectable = filtered.filter((it) => !it.is_cloud_sync && it.safety !== 'PROTECTED' && it.status_v2 !== '보호 파일');
  if (selectable.length === 0) {
    return alert(uiText("web_120", "현재 화면(필터)에 선택 가능한 정리 대상 파일이 없습니다. (모든 항목이 시스템/클라우드 보호 대상입니다)"));
  }
  const allSelected = selectable.every((it) => cleanerSelectedPaths.has(it.path));
  selectable.forEach((it) => {
    if (allSelected) cleanerSelectedPaths.delete(it.path);
    else cleanerSelectedPaths.add(it.path);
  });
  renderCleanerTable();
}

function clearCleanerHiddenSelections() {
  const filtered = getFilteredCleanerCandidates();
  const visiblePaths = new Set(filtered.map((it) => it.path));
  for (const p of Array.from(cleanerSelectedPaths)) {
    if (!visiblePaths.has(p)) {
      cleanerSelectedPaths.delete(p);
    }
  }
  updateCleanerRecycleButton();
  renderCleanerTable();
}

function updateCleanerRecycleButton() {
  const btn = document.getElementById('btn-recycle-cleaner');
  if (!btn) return;
  const filtered = getFilteredCleanerCandidates();
  const visibleSelectedCount = filtered.filter((it) => cleanerSelectedPaths.has(it.path)).length;
  const totalCount = cleanerSelectedPaths.size;
  const hiddenCount = totalCount - visibleSelectedCount;

  btn.disabled = recycleBusy || totalCount === 0;
  if (recycleBusy) {
    btn.innerText = uiText("web_121", "휴지통 이동 확인 중…");
  } else if (totalCount === 0) {
    btn.innerText = uiText("web_122", "🗑️ 선택 항목(0개) 휴지통 이동");
  } else if (visibleSelectedCount === totalCount) {
    btn.innerText = uiText("web_123", "🗑️ 선택 항목({p1}개) 휴지통 이동", { p1: (totalCount) });
  } else {
    btn.innerText = uiText("web_124", "🗑️ 선택 항목(현재 화면 {p1}개 / 전체 {p2}개) 휴지통 이동", { p1: (visibleSelectedCount), p2: (totalCount) });
  }

  const hiddenBtn = document.getElementById('c-btn-clear-hidden');
  if (hiddenBtn) {
    if (hiddenCount > 0) {
      hiddenBtn.style.display = 'inline-block';
      hiddenBtn.innerText = uiText("web_125", "⚠️ 다른 필터 선택({p1}개) 해제", { p1: (hiddenCount) });
      hiddenBtn.title = uiText("web_126", "현재 필터에 보이지 않는 선택 항목 {p1}개를 선택 해제합니다.", { p1: (hiddenCount) });
    } else {
      hiddenBtn.style.display = 'none';
    }
  }
}

function cleanerPrevPage() {
  if (cleanerCurrentPage > 0) {
    cleanerCurrentPage--;
    renderCleanerTable();
  }
}

function cleanerNextPage() {
  cleanerCurrentPage++;
  renderCleanerTable();
}

function changeCleanerFilter() {
  cleanerCurrentPage = 0;
  closeCleanerDetailPanel();
  updateCleanerCardHighlights();
  renderCleanerTable();
}

function recycleSelectedCleaner() {
  if (cleanerSelectedPaths.size === 0) return;
  const filtered = getFilteredCleanerCandidates();
  const visibleSelectedCount = filtered.filter((it) => cleanerSelectedPaths.has(it.path)).length;
  const totalCount = cleanerSelectedPaths.size;
  const paths = Array.from(cleanerSelectedPaths);

  let confirmMsg = uiText("web_127", "선택한 {p1}개 항목을 Windows 휴지통으로 이동하시겠습니까?\n\n", { p1: (totalCount) });
  if (visibleSelectedCount !== totalCount) {
    confirmMsg += uiText('approval_other_filters', '⚠️ 주의: 현재 화면(필터)에 보이는 {visible}개 외에, 다른 필터에서 선택된 {hidden}개를 포함하여 총 {total}개가 휴지통으로 이동됩니다.\n\n', {
      visible: visibleSelectedCount, hidden: totalCount - visibleSelectedCount, total: totalCount,
    });
  }
  confirmMsg += uiText('approval_path_preview', '[이동 대상 목록 미리보기 (최대 10개)]:\n');
  paths.slice(0, 10).forEach((p, idx) => {
    confirmMsg += ` ${idx + 1}. ${p}\n`;
  });
  if (paths.length > 10) {
    confirmMsg += uiText('approval_additional_paths', ' ... 외 {count}개\n', { count: paths.length - 10 });
  }
  confirmMsg += uiText('approval_recycle_note', '\n* 삭제된 파일은 Windows 휴지통에서 복원할 수 있습니다.');

  runPlannedRecycle('cleaner', paths, pywebview.api.simulate_recycle_plan, pywebview.api.recycle_files, confirmMsg).then((res) => {
    if (!res) return;
    showCleanupHistoryResult(res);
    let msg = uiText("web_detail_312", "휴지통 이동 결과:\n• 성공: {p1}개 파일 이동 완료", { p1: (res.recycled) });
    if (res.blocked > 0) {
      msg += uiText("web_detail_313", "\n• 안전 차단: {p1}개 (OneDrive/클라우드 및 시스템 보호)", { p1: (res.blocked) });
    }
    if (res.failed > 0) {
      msg += uiText("web_detail_314", "\n• 이동 실패: {p1}개 (파일 사용 중 또는 잠김)", { p1: (res.failed) });
    }
    alert(res.history_summary ? cleanupCountText(res.history_summary.counts) : msg);
    cleanerSelectedPaths.clear();
    closeCleanerDetailPanel();
    startCleanerScan(); // Refresh scan
  });
}

// Cleaner Subtabs: TOP 20, Empty Folders, Zero Byte
let currentTop20Mode = 'files';
let lastTop20Data = null;

function switchTop20Mode(mode) {
  currentTop20Mode = mode;
  const btnFiles = document.getElementById('top20-btn-files');
  const btnFolders = document.getElementById('top20-btn-folders');
  if (btnFiles && btnFolders) {
    if (mode === 'files') {
      btnFiles.style.background = 'var(--primary)';
      btnFiles.style.color = 'var(--on-primary)';
      btnFiles.style.fontWeight = '700';
      btnFolders.style.background = 'transparent';
      btnFolders.style.color = 'var(--text-muted)';
      btnFolders.style.fontWeight = '600';
    } else {
      btnFolders.style.background = 'var(--primary)';
      btnFolders.style.color = 'var(--on-primary)';
      btnFolders.style.fontWeight = '700';
      btnFiles.style.background = 'transparent';
      btnFiles.style.color = 'var(--text-muted)';
      btnFiles.style.fontWeight = '600';
    }
  }
  const currentFolder = document.getElementById('cleaner-path') ? document.getElementById('cleaner-path').value.trim() : '';
  if (currentFolder && (!lastTop20Data || lastTop20Data._folder !== currentFolder)) {
    loadTop20Analysis();
    return;
  }
  renderTop20Table();
}

function renderTop20Table() {
  const tbody = document.getElementById('c-top20-tbody');
  const thExtra = document.getElementById('c-top20-th-extra');
  if (!tbody) return;
  tbody.innerHTML = '';

  if (!lastTop20Data) {
    tbody.innerHTML = ("<tr><td colspan=\"4\" style=\"text-align: center; color: var(--text-muted); padding: 30px;\">" + escapeHtml(uiText("markup_315_1", "[분석 새로고침]을 누르면 점유율이 높은 상위 파일 및 폴더가 표시됩니다.")) + "</td></tr>");
    return;
  }

  const totalSize = lastTop20Data.total_size || 0;
  const errorCount = lastTop20Data.error_count || 0;

  if (errorCount > 0) {
    const errTr = document.createElement('tr');
    errTr.innerHTML = `<td colspan="4" style="background: var(--danger-bg); color: var(--danger-color); padding: 8px 14px; font-size: 12px; border-bottom: 1px solid var(--danger-outline);">${escapeHtml(uiText("markup_316_1", "⚠️ 접근 권한 부족 등으로 건너뛴 항목이 "))}${errorCount.toLocaleString()}${escapeHtml(uiText("markup_316_2", "개 있습니다. (부분 결과)"))}</td>`;
    tbody.appendChild(errTr);
  }

  if (currentTop20Mode === 'files') {
    if (thExtra) thExtra.textContent = uiText("web_128", "구분");
    const files = lastTop20Data.top_files || [];
    if (files.length === 0) {
      tbody.innerHTML = ("<tr><td colspan=\"4\" style=\"text-align: center; color: var(--text-muted); padding: 30px;\">" + escapeHtml(uiText("markup_318_1", "검색된 대용량 파일이 없습니다.")) + "</td></tr>");
      return;
    }
    let rank = 1;
    files.forEach((f) => {
      const pct = totalSize > 0 ? ((f.size / totalSize) * 100).toFixed(1) : '0.0';
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>${rank++}</td>
        <td title="${escapeHtml(f.path)}" style="word-break: break-all;">${escapeHtml(f.path)}</td>
        <td style="text-align: right; white-space: nowrap;">
          <div style="font-weight: 600;">${escapeHtml(f.size_str)}</div>
          <div style="font-size: 11px; color: var(--text-muted);">${pct}%</div>
        </td>
        <td><span class="badge badge-primary">${escapeHtml(uiText("markup_319_1", "대용량 파일"))}</span></td>
      `;
      tbody.appendChild(tr);
    });
  } else {
    if (thExtra) thExtra.textContent = uiText("web_129", "하위 파일 수");
    const folders = lastTop20Data.top_folders || [];
    if (folders.length === 0) {
      tbody.innerHTML = ("<tr><td colspan=\"4\" style=\"text-align: center; color: var(--text-muted); padding: 30px;\">" + escapeHtml(uiText("markup_321_1", "검색된 하위 폴더가 없습니다.")) + "</td></tr>");
      return;
    }
    let rank = 1;
    folders.forEach((f) => {
      const pct = totalSize > 0 ? ((f.size / totalSize) * 100).toFixed(1) : '0.0';
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>${rank++}</td>
        <td title="${escapeHtml(f.path)}" style="word-break: break-all;">${escapeHtml(f.path)}</td>
        <td style="text-align: right; white-space: nowrap;">
          <div style="font-weight: 600;">${escapeHtml(f.size_str)}</div>
          <div style="font-size: 11px; color: var(--text-muted);">${pct}%</div>
        </td>
        <td><span class="badge badge-secondary" style="font-size: 11px;">📁 ${Number(f.file_count || 0).toLocaleString()}${escapeHtml(uiText("markup_322_1", "개"))}</span></td>
      `;
      tbody.appendChild(tr);
    });
  }
}

function loadTop20Analysis(force = false) {
  const folder = document.getElementById('cleaner-path') ? document.getElementById('cleaner-path').value.trim() : '';
  if (!folder) return alert(uiText("web_130", "검사할 폴더를 지정하세요."));

  // If already cached for this folder and not forced, render immediately
  if (!force && lastTop20Data && lastTop20Data._folder === folder) {
    renderTop20Table();
    return;
  }

  const tbody = document.getElementById('c-top20-tbody');
  const btnRefresh = document.getElementById('btn-top20-refresh');
  if (btnRefresh) btnRefresh.disabled = true;

  if (tbody) {
    tbody.innerHTML = `
      <tr>
        <td colspan="4" style="text-align: center; padding: 35px;">
          <div class="progress-bar-indeterminate" style="margin: 0 auto 12px; max-width: 320px;"></div>
          <div style="font-size: 13px; color: var(--navy); font-weight: 600;"><span class="ui-spinner"></span> ${escapeHtml(uiText("markup_324_1", "대용량 점유 항목(TOP 20)을 심층 분석 중입니다..."))}</div>
          <div style="font-size: 11px; color: var(--text-muted); margin-top: 4px;">${escapeHtml(uiText("markup_324_2", "대용량 드라이브는 파일 수에 따라 수 초에서 수십 초 정도 소요될 수 있습니다."))}</div>
        </td>
      </tr>
    `;
  }

  pywebview.api.get_top_large(folder).then((res) => {
    res._folder = folder;
    lastTop20Data = res;
    renderTop20Table();
  }).catch((err) => {
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="4" style="text-align: center; color: var(--danger-color); padding: 30px;">${escapeHtml(uiText("markup_325_1", "분석 중 오류 발생: "))}${escapeHtml(String(err))}</td></tr>`;
    }
  }).finally(() => {
    if (btnRefresh) btnRefresh.disabled = false;
  });
}

let emptyFolderList = [];

function onEmptyHeaderCheck(masterChk) {
  const isChecked = !!(masterChk && masterChk.checked);
  emptyFolderList.forEach((_, idx) => {
    const cb = document.getElementById(`empty-chk-${idx}`);
    if (cb) cb.checked = isChecked;
  });
  updateEmptyDeleteButton();
}

function onEmptyRowCheck() {
  const masterChk = document.getElementById('empty-th-chk');
  let checkedCount = 0;
  emptyFolderList.forEach((_, idx) => {
    const cb = document.getElementById(`empty-chk-${idx}`);
    if (cb && cb.checked) checkedCount++;
  });

  if (masterChk) {
    if (checkedCount === 0) {
      masterChk.checked = false;
      masterChk.indeterminate = false;
    } else if (checkedCount === emptyFolderList.length) {
      masterChk.checked = true;
      masterChk.indeterminate = false;
    } else {
      masterChk.checked = false;
      masterChk.indeterminate = true;
    }
  }
  updateEmptyDeleteButton();
}

function updateEmptyDeleteButton() {
  let checkedCount = 0;
  emptyFolderList.forEach((_, idx) => {
    const cb = document.getElementById(`empty-chk-${idx}`);
    if (cb && cb.checked) checkedCount++;
  });
  const btn = document.getElementById('btn-del-empty');
  if (btn) {
    btn.disabled = (checkedCount === 0);
    btn.innerText = uiText("web_131", "🗑️ 빈 폴더 휴지통 이동 ({p1}개 선택됨)", { p1: (checkedCount) });
  }
}

function scanEmptyFolders() {
  const folder = document.getElementById('cleaner-path') ? document.getElementById('cleaner-path').value.trim() : '';
  if (!folder) return alert(uiText("web_132", "검사할 폴더를 지정하세요."));

  const btnScan = document.getElementById('btn-scan-empty');
  const btnDel = document.getElementById('btn-del-empty');
  const masterChk = document.getElementById('empty-th-chk');
  const summaryTxt = document.getElementById('empty-summary-txt');
  const tbody = document.getElementById('c-empty-tbody');

  if (btnScan) btnScan.disabled = true;
  if (btnDel) {
    btnDel.disabled = true;
    btnDel.innerText = uiText("web_133", "🗑️ 빈 폴더 휴지통 이동");
  }
  if (masterChk) {
    masterChk.checked = false;
    masterChk.indeterminate = false;
    masterChk.disabled = true;
  }
  if (summaryTxt) summaryTxt.innerText = uiText("web_134", "탐색 진행 중...");

  tbody.innerHTML = `
    <tr>
      <td colspan="3" style="text-align: center; padding: 35px;">
        <div class="progress-bar-indeterminate" style="margin: 0 auto 12px; max-width: 320px;"></div>
        <div style="font-size: 13px; color: var(--navy); font-weight: 600;"><span class="ui-spinner"></span> ${escapeHtml(uiText("markup_330_1", "빈 폴더를 정밀 탐색 중입니다..."))}</div>
        <div style="font-size: 11px; color: var(--text-muted); margin-top: 4px;">${escapeHtml(uiText("markup_330_2", "보호 경로와 숨김·시스템·읽기 전용 폴더, 정션 및 재파스 경로는 자동 제외됩니다."))}</div>
      </td>
    </tr>
  `;

  pywebview.api.find_empty_folders(folder).then((res) => {
    emptyFolderList = (res && res.folders) ? res.folders : [];
    const scanned = (res && typeof res.total_scanned === 'number') ? res.total_scanned : 0;
    const skipped = (res && typeof res.protected_skipped === 'number') ? res.protected_skipped : 0;
    const errors = res?.error_count || 0;

    tbody.innerHTML = '';
    if (summaryTxt) {
      summaryTxt.innerText = uiText("web_135", "총 {p1}개 경로 확인 · 보호 제외 {p2}개 · 접근 오류 {p3}개", { p1: (scanned.toLocaleString()), p2: (skipped.toLocaleString()), p3: (errors.toLocaleString()) });
    }

    if (emptyFolderList.length === 0) {
      tbody.innerHTML = ("<tr><td colspan=\"3\" style=\"text-align: center; padding: 30px; color: var(--text-muted);\">" + escapeHtml(uiText("markup_332_1", "탐색 완료 · 삭제 대상 빈 폴더가 없습니다 (0개 발견).")) + "</td></tr>");
      if (masterChk) {
        masterChk.checked = false;
        masterChk.indeterminate = false;
        masterChk.disabled = true;
      }
      if (btnDel) btnDel.disabled = true;
      return;
    }

    if (masterChk) {
      masterChk.checked = false;
      masterChk.indeterminate = false;
      masterChk.disabled = false;
    }

    emptyFolderList.forEach((p, idx) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td style="text-align: center;"><input type="checkbox" id="empty-chk-${idx}" value="${escapeHtml(p)}" onchange="onEmptyRowCheck()"></td>
        <td style="word-break: break-all;">${escapeHtml(p)}</td>
        <td><span class="badge badge-safe">${escapeHtml(uiText("markup_333_1", "비어있음 (안전)"))}</span></td>
      `;
      tbody.appendChild(tr);
    });

    updateEmptyDeleteButton();
  }).catch((err) => {
    tbody.innerHTML = `<tr><td colspan="3" style="text-align: center; color: var(--danger-color); padding: 30px;">${escapeHtml(uiText("markup_334_1", "빈 폴더 탐색 실패: "))}${escapeHtml(String(err))}</td></tr>`;
    if (summaryTxt) summaryTxt.innerText = uiText("web_136", "탐색 실패");
  }).finally(() => {
    if (btnScan) btnScan.disabled = false;
  });
}

function deleteEmptyFoldersAction() {
  if (recycleBusy) return;
  const selected = [];
  emptyFolderList.forEach((p, idx) => {
    const cb = document.getElementById(`empty-chk-${idx}`);
    if (cb && cb.checked) selected.push(p);
  });
  if (selected.length === 0) return alert(uiText("web_137", "삭제할 빈 폴더를 선택하세요."));
  if (!confirm(uiText("web_138", "선택한 {p1}개 빈 폴더를 휴지통으로 안전하게 이동하시겠습니까?\n(* 이동 직전 폴더 내 파일 생성 여부를 재검증합니다.)", { p1: (selected.length) }))) return;

  const btnDel = document.getElementById('btn-del-empty');
  if (btnDel) btnDel.disabled = true;
  recycleBusy = true;

  pywebview.api.delete_empty_folders(selected).then((res) => {
    showCleanupHistoryResult(res);
    let msg = uiText("web_detail_338", "{p1}개 빈 폴더가 휴지통으로 이동되었습니다.", { p1: (res.deleted) });
    if (res.failed > 0) {
      msg += uiText("web_detail_339", "\n({p1}개 폴더는 보호 정책 또는 내부 파일 감지로 건너뛰었습니다.)", { p1: (res.failed) });
    }
    alert(res.history_summary ? cleanupCountText(res.history_summary.counts) : msg);
    scanEmptyFolders();
  }).catch((err) => {
    alert(uiText("web_139", "빈 폴더 삭제 중 오류 발생: {p1}", { p1: (err) }));
    if (btnDel) btnDel.disabled = false;
  }).finally(() => {
    recycleBusy = false;
  });
}

let zeroFileList = [];
const zeroSelectedPaths = new Set();

function scanZeroByteFiles() {
  if (recycleBusy) return;
  if (!ensureApiReady(uiText("web_140", "0바이트 파일 탐색"))) return;
  const folder = document.getElementById('cleaner-path').value.trim();
  if (!folder) return alert(uiText("web_141", "검사할 폴더를 지정하세요."));

  const btnScan = document.getElementById('btn-scan-zero');
  if (btnScan) btnScan.disabled = true;

  zeroSelectedPaths.clear();
  recyclePreviews.delete('zero');
  const masterChk = document.getElementById('th-zero-master');
  if (masterChk) {
    masterChk.checked = false;
    masterChk.indeterminate = false;
    masterChk.disabled = true;
  }
  updateZeroSelectionUI();

  const tbody = document.getElementById('c-zero-tbody');
  tbody.innerHTML = `
    <tr>
      <td colspan="4" style="text-align: center; padding: 35px;">
        <div class="progress-bar-indeterminate" style="margin: 0 auto 12px; max-width: 320px;"></div>
        <div style="font-size: 13px; color: var(--navy); font-weight: 600;"><span class="ui-spinner"></span> ${escapeHtml(uiText("markup_343_1", "0바이트 파일을 정밀 탐색 중입니다..."))}</div>
        <div style="font-size: 11px; color: var(--text-muted); margin-top: 4px;">${escapeHtml(uiText("markup_343_2", "시스템 구성 및 필수 개발 런타임 파일은 안전 보호 정책에 따라 자동 보존됩니다."))}</div>
      </td>
    </tr>
  `;

  pywebview.api.find_zero_byte(folder).then((res) => {
    tbody.innerHTML = '';
    zeroFileList = res.files || [];
    const summaryTxt = document.getElementById('zero-summary-txt');
    if (summaryTxt) {
      summaryTxt.innerText = uiText("web_142", "(총 {p1}개 발견: 정리 가능 {p2}개, 보호 {p3}개)", { p1: (zeroFileList.length), p2: (res.cleanable_count || 0), p3: (res.protected_count || 0) });
    }

    if (zeroFileList.length === 0) {
      tbody.innerHTML = ("<tr><td colspan=\"4\" style=\"text-align: center; padding: 30px; color: var(--text-muted);\">" + escapeHtml(uiText("markup_345_1", "0바이트 파일이 없습니다 (0개 발견).")) + "</td></tr>");
      if (masterChk) {
        masterChk.checked = false;
        masterChk.indeterminate = false;
        masterChk.disabled = true;
      }
      return;
    }

    if (masterChk) {
      masterChk.disabled = false;
    }

    zeroFileList.forEach((f) => {
      const tr = document.createElement('tr');
      const isProt = !!f.is_protected;
      const statusBadge = isProt
        ? `<span class="badge badge-review" title="${escapeHtml(f.protection_reason || uiText("web_detail_347", "보호 파일"))}">${escapeHtml(uiText("markup_346_1", "🛡️ 보호 ("))}${escapeHtml(f.protection_reason || uiText("web_detail_348", "필수 메타데이터"))})</span>`
        : `<span class="badge badge-safe">${escapeHtml(uiText("markup_349_1", "정리 가능"))}</span>`;

      tr.innerHTML = `
        <td style="text-align: center;">
          <input type="checkbox" class="zero-row-chk" data-path="${escapeHtml(f.path)}" ${isProt ? 'disabled' : ''} onchange="onZeroCheckboxChange(this)">
        </td>
        <td title="${escapeHtml(f.path)}" style="${isProt ? 'opacity: 0.75;' : ''}">
          <strong>${escapeHtml(f.filename)}</strong><br>
          <span style="font-size: 11px; color: var(--text-muted); word-break: break-all;">${escapeHtml(f.path)}</span>
        </td>
        <td><span class="badge badge-neutral">${escapeHtml(f.hint)}</span></td>
        <td style="text-align: center;">${statusBadge}</td>
      `;
      tbody.appendChild(tr);
    });
    updateZeroSelectionUI();
  }).catch((err) => {
    tbody.innerHTML = `<tr><td colspan="4" style="text-align: center; padding: 20px; color: var(--danger);">${escapeHtml(uiText("markup_350_1", "검사 중 오류: "))}${escapeHtml(err)}</td></tr>`;
  }).finally(() => {
    if (btnScan) btnScan.disabled = false;
  });
}

function onZeroCheckboxChange(chk) {
  const p = chk.getAttribute('data-path');
  if (!p) return;
  if (chk.checked) {
    zeroSelectedPaths.add(p);
  } else {
    zeroSelectedPaths.delete(p);
  }
  updateZeroSelectionUI();
}

function onZeroMasterCheckChange(masterChk) {
  toggleSelectAllZero(masterChk.checked);
}

function toggleSelectAllZero(selectAll) {
  zeroSelectedPaths.clear();
  const checkboxes = document.querySelectorAll('.zero-row-chk');
  checkboxes.forEach((chk) => {
    if (chk.disabled) return;
    chk.checked = selectAll;
    const p = chk.getAttribute('data-path');
    if (selectAll && p) {
      zeroSelectedPaths.add(p);
    }
  });
  updateZeroSelectionUI();
}

function updateZeroSelectionUI() {
  const btnRecycle = document.getElementById('btn-zero-recycle');
  const count = zeroSelectedPaths.size;
  if (btnRecycle) {
    btnRecycle.innerText = recycleBusy ? uiText("web_143", "휴지통 이동 확인 중…") : uiText("web_144", "🗑️ 선택 항목 ({p1}개) 휴지통 이동", { p1: (count) });
    btnRecycle.disabled = recycleBusy || count === 0;
  }
  const cleanableFiles = zeroFileList.filter((f) => !f.is_protected);
  const masterChk = document.getElementById('th-zero-master');
  if (masterChk) {
    if (cleanableFiles.length > 0 && count === cleanableFiles.length) {
      masterChk.checked = true;
      masterChk.indeterminate = false;
    } else if (count > 0 && count < cleanableFiles.length) {
      masterChk.checked = false;
      masterChk.indeterminate = true;
    } else {
      masterChk.checked = false;
      masterChk.indeterminate = false;
    }
  }
}

function simulateZeroCleanup() {
  if (!ensureApiReady(uiText("web_145", "정리 시뮬레이션"))) return;
  if (zeroSelectedPaths.size === 0) {
    return alert(uiText("web_146", "시뮬레이션할 0바이트 파일을 선택하세요. (보호 대상 외 일반 파일만 선택 가능)"));
  }

  const paths = Array.from(zeroSelectedPaths);
  const scanned = zeroFileList;
  pywebview.api.simulate_zero_byte_plan(paths).then((res) => {
    if (scanned !== zeroFileList) return;
    rememberRecyclePreview('zero', paths, res);
    let msg = uiText("web_detail_355", "[0바이트 파일 정리 사전 시뮬레이션 (Dry Run) 결과]\n\n");
    msg += uiText("web_detail_356", "• 정리 대상 (휴지통 이동 가능): {p1}개\n", { p1: (res.reclaimable_count) });
    msg += uiText("web_detail_357", "• 안전 차단 (보호/수정 감지): {p1}개\n\n", { p1: (res.blocked_count) });
    if (res.blocked_count > 0 && res.blocked_files) {
      msg += uiText("web_detail_358", "[차단된 항목 사유]\n");
      res.blocked_files.slice(0, 5).forEach((b) => {
        msg += `- ${b.path}: ${b.reason}\n`;
      });
      if (res.blocked_files.length > 5) {
        msg += uiText("web_detail_359", "... 외 {p1}건 차단\n", { p1: (res.blocked_files.length - 5) });
      }
      msg += `\n`;
    }
    msg += uiText("web_detail_360", "정리 대상 {p1}개는 [휴지통 이동] 시 Windows 휴지통으로 안전하게 이동됩니다.", { p1: (res.reclaimable_count) });
    alert(msg);
  }).catch((err) => {
    alert(uiText("web_147", "시뮬레이션 중 오류 발생: {p1}", { p1: (err) }));
  });
}

function recycleSelectedZero() {
  if (!ensureApiReady(uiText("web_148", "0바이트 파일 휴지통 이동"))) return;
  const count = zeroSelectedPaths.size;
  if (count === 0) return alert(uiText("web_149", "휴지통으로 이동할 파일을 선택하세요."));

  const paths = Array.from(zeroSelectedPaths);
  runPlannedRecycle('zero', paths, pywebview.api.simulate_zero_byte_plan, pywebview.api.recycle_zero_byte_files,
    uiText("web_detail_364", "선택한 {p1}개의 0바이트 파일을 Windows 휴지통으로 이동하시겠습니까?", { p1: (count) })).then((res) => {
    if (!res) return;
    showCleanupHistoryResult(res);
    alert(res.history_summary ? cleanupCountText(res.history_summary.counts)
      : uiText("web_150", "휴지통 이동 완료!\n\n• 성공 (휴지통 이동): {p1}개\n• 안전 차단: {p2}개\n• 실패: {p3}개", { p1: (res.recycled), p2: (res.blocked), p3: (res.failed) }));
    zeroSelectedPaths.clear();
    scanZeroByteFiles();
  }).catch((err) => {
    alert(uiText("web_151", "휴지통 이동 중 오류: {p1}", { p1: (err) }));
  });
}

// -------------------------------------------------------------
// 4. View 3: 스마트 파일 정리
// -------------------------------------------------------------
let editingDownloadRule = '';
let downloadRulesBusy = false;

function editDownloadRule(rule = null) {
  editingDownloadRule = rule?.id || '';
  document.getElementById('download-rule-ext').value = rule?.extensions.join(', ') || '';
  document.getElementById('download-rule-destination').value = rule?.destination || '';
  document.getElementById('download-rule-save').textContent = rule ? uiText("web_152", "수정 저장") : uiText("web_153", "등록");
  document.getElementById('download-rule-cancel').hidden = !rule;
}

async function updateDownloadRules(method, args = [], message = '') {
  if (!isApiReady() || downloadRulesBusy) return;
  downloadRulesBusy = true;
  const status = document.getElementById('download-rules-status');
  try {
    const result = await pywebview.api[method](...args);
    if (result.error) {
      status.textContent = result.error;
      return;
    }
    const list = document.getElementById('download-rules-list');
    list.replaceChildren();
    for (const rule of result.rules) {
      const item = document.createElement('li');
      const edit = document.createElement('button');
      const remove = document.createElement('button');
      edit.type = remove.type = 'button';
      edit.className = remove.className = 'btn btn-outline btn-sm';
      edit.textContent = uiText("web_154", "수정");
      remove.textContent = uiText("web_155", "삭제");
      edit.onclick = () => editDownloadRule(rule);
      remove.onclick = () => {
        if (confirm(uiText("web_156", "{p1} 규칙을 삭제하시겠습니까?", { p1: (rule.extensions.join(', ')) }))) {
          updateDownloadRules('delete_download_rule', [rule.id], uiText("web_detail_372", "사용자 규칙을 삭제했습니다."));
        }
      };
      const note = rule.notice ? ` · ${rule.notice}` : '';
      item.append(`${rule.extensions.join(', ')} → ${rule.destination}${note} `, edit, ' ', remove);
      list.append(item);
    }
    status.textContent = message || (result.rules.length ? '' : uiText("web_157", "등록된 사용자 규칙이 없습니다."));
    if (message) {
      editDownloadRule();
      if (downloadsScanData) scanDownloadsAction();
    }
  } catch (error) {
    status.textContent = String(error);
  } finally {
    downloadRulesBusy = false;
  }
}

function refreshDownloadRules() {
  updateDownloadRules('get_download_rules');
}

function saveDownloadRule() {
  updateDownloadRules('save_download_rule', [
    document.getElementById('download-rule-ext').value,
    document.getElementById('download-rule-destination').value,
    editingDownloadRule,
  ], uiText("web_detail_374", "사용자 규칙을 저장했습니다."));
}

function resetDownloadRules() {
  if (confirm(uiText("web_158", "사용자 분류 규칙을 모두 삭제하고 기본 분류를 복원하시겠습니까?"))) {
    updateDownloadRules('reset_download_rules', [true], uiText("web_detail_376", "기본 분류를 복원했습니다."));
  }
}

function readDownloadsScope() {
  const classification = document.getElementById('dl-classification').value;
  const photoPeriod = ['year', 'month', 'day'].includes(classification) ? classification : null;
  return {
    folder: document.getElementById('dl-folder-input').value.trim(),
    recursive: document.getElementById('dl-include-subfolders').checked,
    detailed: classification === 'detail',
    photoPeriod,
    useMtime: photoPeriod !== null && document.getElementById('dl-photo-mtime').checked,
    collection: classification === 'collect' ? {
      sources: document.getElementById('dl-collect-sources').value.split(/\r?\n/).map(value => value.trim()).filter(Boolean),
      destination: document.getElementById('dl-collect-destination').value.trim(),
      extensions: document.getElementById('dl-collect-extensions').value.trim(),
      operation: document.getElementById('dl-collect-operation').value,
      relative: document.getElementById('dl-collect-relative').checked,
    } : null,
    version: downloadsScopeVersion,
  };
}

function downloadsScopeMatches(scope) {
  const current = readDownloadsScope();
  return scope && scope.folder === current.folder && scope.recursive === current.recursive
    && scope.detailed === current.detailed && scope.photoPeriod === current.photoPeriod
    && scope.useMtime === current.useMtime && scope.version === current.version
    && JSON.stringify(scope.collection) === JSON.stringify(current.collection);
}

function installExternalCopy() {
  const collection = document.getElementById('dl-collect-options');
  if (!collection || document.getElementById('external-copy') || !pywebview.api.start_external_copy_preview) return;
  const panel = document.createElement('details');
  panel.id = 'external-copy';
  panel.className = 'help-section-card';
  panel.innerHTML = `
    <summary><!--ui:panel_28-->USB·외장하드 안전 복사</summary>
    <p><!--ui:panel_29-->위에서 복사를 선택하고 원본과 외장 장치의 기존 대상 폴더를 지정하세요. SHA-256이 일치한 복사본을 확정합니다. 취소해도 원본과 확정된 복사본, 미완료 임시본은 보존됩니다.</p>
    <div class="control-bar" style="flex-wrap: wrap;">
      <label><input type="checkbox" id="external-copy-hidden" checked><!--ui:panel_30--> 숨김 제외</label>
      <label><input type="checkbox" id="external-copy-temporary" checked><!--ui:panel_31--> 임시 파일 제외</label>
      <button type="button" class="btn btn-primary" id="external-copy-preview"><!--ui:panel_32-->안전 복사 사전 점검</button>
      <button type="button" class="btn btn-success" id="external-copy-approve" disabled><!--ui:panel_33-->승인 후 안전 복사</button>
      <button type="button" class="btn btn-outline" id="external-copy-cancel" disabled><!--ui:panel_34-->작업 취소</button>
    </div>
    <div class="progress-track" hidden><div class="progress-bar" id="external-copy-progress"></div></div>
    <p id="external-copy-volume"></p>
    <p id="external-copy-status" role="status"></p>
    <div class="control-bar" style="flex-wrap: wrap;" hidden>
      <button type="button" class="btn btn-outline btn-sm" id="external-copy-prev"><!--ui:panel_06-->이전 페이지</button>
      <button type="button" class="btn btn-outline btn-sm" id="external-copy-next"><!--ui:panel_07-->다음 페이지</button>
      <span id="external-copy-page"></span>
    </div>
    <div style="overflow-x: auto;" hidden>
      <table data-ui-aria-label="panel_27" class="data-table" aria-label="외장 장치 복사 목록">
        <thead><tr><th><!--ui:panel_35-->원본</th><th><!--ui:panel_36-->대상</th><th><!--ui:panel_12-->용량</th><th><!--ui:panel_37-->상태·사유</th></tr></thead>
        <tbody id="external-copy-rows"></tbody>
      </table>
    </div>`;
  collection.append(panel);
  const find = name => panel.querySelector('#external-copy-' + name);
  const start = find('preview');
  const approve = find('approve');
  const cancel = find('cancel');
  const status = find('status');
  const volume = find('volume');
  const bar = find('progress');
  const rows = find('rows');
  const table = rows.closest('table').parentElement;
  const previous = find('prev');
  const next = find('next');
  const pageText = find('page');
  const labels = {
    ready: '복사 가능', success: '성공', failed: '실패', skipped: '건너뜀', incomplete: '미완료',
  };
  const number = value => BigInt(value).toLocaleString('ko-KR');
  let id = null;
  let request = 0;
  let scope = null;
  let options = null;
  let current = null;
  let busy = false;
  let lastRows = '';
  const filters = () => [find('hidden').checked, find('temporary').checked];
  const matches = () => downloadsScopeMatches(scope) && filters().every((value, index) => value === options?.[index]);

  function setBusy(active) {
    busy = active;
    start.disabled = active;
    cancel.disabled = !active || !id;
    approve.disabled = active || !current?.can_approve || !matches() || downloadsMoving;
    bar.parentElement.hidden = !active;
  }

  function render(result) {
    current = result;
    const active = ['checking', 'copying', 'cancelling'].includes(result.status);
    setBusy(active);
    if (result.status === 'cancelling') cancel.disabled = true;
    if (result.volume) {
      const target = result.volume;
      const copySize = (label, value) => uiText('byte_labeled', '{label} {bytes} B', { label: uiLabel(label), bytes: number(value) });
      volume.textContent = [
        target.destination, `${target.mount} ${target.label || ''} (${target.filesystem})`,
        uiText('copy_volume_number', '볼륨 번호 {serial}', { serial: target.serial }),
        copySize('여유', target.free_bytes), copySize('필요', result.required_bytes),
        copySize('전체 목록', result.listed_bytes), copySize('복사 대상', result.total_bytes),
      ].join(' · ');
    }
    const states = {
      checking: '대상 장치와 파일 목록 확인 중…', copying: '안전 복사 중…',
      cancelling: '취소 처리 중…', ready: '사전 점검 완료', completed: '복사 작업 종료', stopped: '복사 중단',
      failed: '사전 점검 실패', cancelled: '작업 취소',
    };
    const phases = { source: '원본 SHA-256 확인', copy: '임시 복사본 기록', verify: '임시 복사본 검증' };
    const counts = Object.entries(result.counts).map(([key, value]) => uiText('count_labeled', '{label} {count}개', {
      label: uiLabel(labels[key]), count: number(value),
    }));
    status.textContent = [
      uiLabel(states[result.status]), uiLabel(result.reason), ...counts,
      uiText('count_events', '{label} {count}건', { label: uiLabel('보호 제외'), count: number(result.protected_count) }),
      uiLabel(phases[result.phase]), result.current,
    ].filter(Boolean).join(' · ');
    if (active) {
      const total = BigInt(result.total_bytes);
      if (result.status === 'copying' && total > 0n) {
        setScanMeter(bar, 'measured', Number(BigInt(result.copied_bytes) * 100n / total));
      } else {
        setScanMeter(bar, 'indeterminate');
      }
    }
    const serialized = JSON.stringify(result.rows);
    if (serialized !== lastRows) {
      lastRows = serialized;
      rows.replaceChildren();
      for (const item of result.rows) {
        const row = rows.insertRow();
        const detail = [uiLabel(labels[item.state]), uiLabel(item.reason), item.staged_copy &&
          uiText('staged_copy', '임시 복사본 {path}', { path: item.staged_copy })].filter(Boolean);
        for (const value of [item.source, item.target, `${number(item.size_bytes)} B`, detail.join(' · ')]) {
          const cell = row.insertCell();
          cell.textContent = value;
          cell.style.overflowWrap = 'anywhere';
        }
      }
    }
    table.hidden = !result.rows.length;
    pageText.parentElement.hidden = result.pages <= 1;
    pageText.textContent = `${result.page + 1} / ${result.pages}`;
    previous.disabled = result.page === 0;
    next.disabled = result.page + 1 >= result.pages;
    previous.onclick = () => poll(result.page - 1);
    next.onclick = () => poll(result.page + 1);
    return active;
  }

  async function poll(page = 0) {
    const token = ++request;
    try {
      const result = await pywebview.api.get_external_copy(id, page);
      if (token !== request) return;
      if (result.error) throw new Error(result.error);
      if (render(result)) setTimeout(() => { if (token === request) poll(page); }, 200);
    } catch (error) {
      if (token !== request) return;
      current = null;
      setBusy(false);
      status.textContent = uiText("web_159", "복사 상태 조회 실패 · {p1}", { p1: (error.message || error) });
    }
  }

  function scopeChanged() {
    if (current?.can_approve && !matches()) {
      approve.disabled = true;
      if (!busy) status.textContent = uiText("web_160", "입력 조건이 바뀌었습니다. 사전 점검을 다시 실행하세요.");
    }
  }
  panel.addEventListener('scopechange', scopeChanged);
  find('hidden').onchange = find('temporary').onchange = scopeChanged;

  start.onclick = async () => {
    if (busy || downloadsMoving || !ensureApiReady(uiText("web_161", "USB·외장하드 안전 복사"))) return;
    scope = readDownloadsScope();
    const target = scope.collection;
    if (!target || target.operation !== 'COPY') {
      status.textContent = uiText("web_162", "파일 모으기 방식을 복사로 선택하세요.");
      return;
    }
    if (!target.destination || ![scope.folder, ...target.sources].some(Boolean)) {
      status.textContent = uiText("web_163", "원본과 기존 대상 폴더의 전체 경로를 지정하세요.");
      return;
    }
    options = filters();
    request++;
    id = current = null;
    lastRows = '';
    rows.replaceChildren();
    table.hidden = pageText.parentElement.hidden = true;
    volume.textContent = '';
    status.textContent = uiText("web_164", "대상 장치와 파일 목록 확인 중…");
    setBusy(true);
    setScanMeter(bar, 'indeterminate');
    try {
      const sources = [scope.folder, ...target.sources].filter(Boolean);
      const preview = await pywebview.api.start_external_copy_preview(
        sources, target.destination, target.extensions, scope.recursive, target.relative, ...options,
      );
      if (preview.error) throw new Error(preview.error);
      id = preview.job_id;
      setBusy(true);
      await poll();
    } catch (error) {
      setBusy(false);
      status.textContent = uiText("web_165", "사전 점검 시작 실패 · {p1}", { p1: (error.message || error) });
    }
  };

  approve.onclick = async () => {
    if (busy || downloadsMoving || !current?.can_approve || !matches()) return;
    const approval = uiText('copy_approval', '{destination}\n\n복사 가능 {count}개 파일, {bytes} B를 안전 복사하시겠습니까?', {
      destination: current.volume.destination, count: number(current.counts.ready), bytes: number(current.total_bytes),
    });
    if (!confirm(approval)) return;
    setBusy(true);
    setScanMeter(bar, 'indeterminate');
    try {
      const result = await pywebview.api.approve_external_copy(id);
      if (result.error) throw new Error(result.error);
      await poll();
    } catch (error) {
      setBusy(false);
      status.textContent = uiText("web_166", "복사 시작 실패 · {p1}", { p1: (error.message || error) });
    }
  };

  cancel.onclick = async () => {
    cancel.disabled = true;
    try {
      const result = await pywebview.api.cancel_external_copy(id);
      if (result.error && busy) throw new Error(result.error);
    } catch (error) {
      if (!busy) return;
      cancel.disabled = false;
      status.textContent = uiText("web_167", "취소 요청 실패 · {p1}", { p1: (error.message || error) });
    }
  };
}

async function addCollectionFolder() {
  const inputId = 'dl-collect-sources';
  if (pendingNativeFolders.has(inputId) || !ensureApiReady(uiText("web_168", "원본 폴더 추가"))) return;
  const scope = readDownloadsScope();
  if (!scope.collection) return;
  pendingNativeFolders.add(inputId);
  try {
    const chosen = await pywebview.api.choose_folder(scope.folder);
    if (!chosen || !downloadsScopeMatches(scope) || downloadsMoving) return;
    const result = await pywebview.api.change_folder_shortcut('select', chosen);
    if (result.error) throw new Error(result.error);
    applyCollectionFolderChoice(scope, result.path);
    if (result.settings_error) alert(result.settings_error);
  } catch (error) {
    alert(uiText("web_169", "폴더 선택 오류: {p1}", { p1: (error) }));
  } finally {
    pendingNativeFolders.delete(inputId);
  }
}

function applyCollectionFolderChoice(scope, path) {
  if (!downloadsScopeMatches(scope) || downloadsMoving) return;
  const compare = value => value.replaceAll('/', '\\').replace(/\\+$/, '').toLowerCase();
  if ([scope.folder, ...scope.collection.sources].some(value => compare(value) === compare(path))) return;
  document.getElementById('dl-collect-sources').value = [...scope.collection.sources, path].join('\n');
  onDownloadsScopeChanged();
}

function onDownloadsScopeChanged() {
  downloadsScopeVersion++;
  document.getElementById('external-copy')?.dispatchEvent(new Event('scopechange'));
  downloadsScanScope = downloadsScanData = null;
  downloadsSelectedItems.clear();
  closeDownloadsPlanModal();
  document.getElementById('dl-filter-cat').value = 'ALL';
  const scope = readDownloadsScope();
  document.getElementById('dl-collect-options').hidden = scope.collection === null;
  const filters = document.getElementById('dl-detail-filters');
  filters.hidden = filters.disabled = !scope.detailed;
  document.getElementById('dl-photo-mtime-option').hidden = scope.photoPeriod === null;
  if (scope.photoPeriod === null) document.getElementById('dl-photo-mtime').checked = false;
  document.getElementById('dl-category-cards').style.display = 'none';
  document.getElementById('dl-extra-cat-bar').style.display = 'none';
  document.getElementById('dl-cloud-warn-banner').style.display = 'none';
  document.getElementById('dl-summary-badge').textContent = uiText("web_170", "(0개 파일)");
  document.getElementById('dl-th-chk').checked = false;
  const tbody = document.getElementById('dl-tbody');
  tbody.replaceChildren();
  const cell = tbody.insertRow().insertCell();
  cell.colSpan = 6;
  cell.textContent = uiText("web_171", "선택한 폴더와 분류 방식으로 분석하세요.");
  updateDownloadsPlanButton();
}

function scanDownloadsAction(postOrganizeInfo = null, targetFolder = null) {
  if (!ensureApiReady(uiText("web_172", "스마트 파일 정리"))) return;
  if (isDownloadsScanning || downloadsMoving) {
    console.log(uiText("web_detail_418", "이미 폴더 분석이 진행 중입니다."));
    return;
  }

  const folderInput = document.getElementById('dl-folder-input');
  const folder = (targetFolder || (folderInput ? folderInput.value.trim() : '')).trim();
  if (!folder) return alert(uiText("web_173", "정리할 폴더를 지정하세요."));

  // If targetFolder was provided, ensure input field reflects it
  if (targetFolder && folderInput && folderInput.value.trim() !== targetFolder) {
    folderInput.value = targetFolder;
  }

  const scope = readDownloadsScope();
  downloadsScanScope = downloadsScanData = null;
  downloadsSelectedItems.clear();
  closeDownloadsPlanModal();
  isDownloadsScanning = true;
  updateDownloadsPlanButton();
  const btnScan = document.getElementById('btn-dl-scan');
  if (btnScan) {
    btnScan.disabled = true;
    btnScan.innerHTML = ("<span class=\"ui-spinner\"></span> " + escapeHtml(uiText("markup_420_1", "분석 중...")) + "");
  }

  const tbody = document.getElementById('dl-tbody');
  if (tbody) {
    const loadingMsg = postOrganizeInfo
      ? uiText("web_detail_421", "파일 정리가 완료되었습니다. 파일 목록을 새로 확인하는 중입니다...")
      : uiText("web_detail_422", "선택한 폴더를 분석 중입니다...");
    tbody.innerHTML = `
      <tr>
        <td colspan="7" style="text-align: center; padding: 35px;">
          <div class="progress-bar-indeterminate" style="margin: 0 auto 12px; max-width: 320px;"></div>
          <div style="font-size: 13px; color: var(--navy); font-weight: 600;"><span class="ui-spinner"></span> ${escapeHtml(loadingMsg)}</div>
          <div style="font-size: 11px; color: var(--text-muted); margin-top: 4px;">${escapeHtml(uiText("markup_423_1", "파일 개수에 따라 수 초 정도 소요될 수 있습니다."))}</div>
        </td>
      </tr>
    `;
  }

  const collect = scope.collection;
  const analysis = collect
    ? pywebview.api.scan_collection([folder, ...collect.sources], collect.destination, collect.extensions,
        scope.recursive, collect.relative, collect.operation)
    : pywebview.api.scan_downloads(folder, scope.recursive, scope.detailed, scope.photoPeriod, scope.useMtime);
  analysis.then((res) => {
    if (!downloadsScopeMatches(scope)) return;
    if (res.error) throw new Error(res.error);
    if (res.folder) folderInput.value = res.folder;
    downloadsScanScope = readDownloadsScope();
    downloadsScanData = res;
    downloadsSelectedItems.clear();

    const cloudBanner = document.getElementById('dl-cloud-warn-banner');
    if (res.is_cloud_sync) {
      if (cloudBanner) {
        cloudBanner.innerHTML = `🛡️ <strong>${escapeHtml(uiText("markup_424_1", "OneDrive / 클라우드 동기화 보호 활성:"))}</strong> ${escapeHtml(uiText("markup_424_2", "선택한 폴더가 클라우드 동기화 경로입니다."))}<br>${escapeHtml(res.cloud_protection_reason || uiText("web_detail_425", "원격 데이터 손실 및 동기화 충돌 방지를 위해 파일 이동 정리가 안전하게 차단됩니다."))}`;
        cloudBanner.style.display = 'block';
      }
    } else {
      if (cloudBanner) cloudBanner.style.display = 'none';
    }

    const cardsEl = document.getElementById('dl-category-cards');
    if (cardsEl) cardsEl.style.display = 'grid';

    const setTxt = (id, txt) => {
      const el = document.getElementById(id);
      if (el) el.innerText = txt;
    };
    const categoryCount = key => uiText('count_items', '{count}개', { count: res.categories[key]?.count || 0 });
    setTxt('dl-stat-doc', categoryCount('문서'));
    setTxt('dl-sz-doc', res.categories['문서']?.size || '0 B');
    setTxt('dl-stat-img', categoryCount('이미지'));
    setTxt('dl-sz-img', res.categories['이미지']?.size || '0 B');
    setTxt('dl-stat-zip', categoryCount('압축파일'));
    setTxt('dl-sz-zip', res.categories['압축파일']?.size || '0 B');
    setTxt('dl-stat-exe', categoryCount('설치·실행파일'));
    setTxt('dl-sz-exe', res.categories['설치·실행파일']?.size || '0 B');

    const mediaCnt = res.categories['미디어(영상·음성)']?.count || 0;
    const devCnt = res.categories['개발·데이터']?.count || 0;
    const etcCnt = res.categories['기타']?.count || 0;
    const extraBar = document.getElementById('dl-extra-cat-bar');
    if (extraBar) {
      setTxt('dl-chip-media', uiText("web_detail_441", "🎵 미디어: {p1}개", { p1: (mediaCnt) }));
      setTxt('dl-chip-dev', uiText("web_detail_442", "💻 개발·데이터: {p1}개", { p1: (devCnt) }));
      setTxt('dl-chip-etc', uiText("web_detail_443", "📁 기타: {p1}개", { p1: (etcCnt) }));
      extraBar.style.display = 'flex';
    }

    const thChk = document.getElementById('dl-th-chk');
    if (thChk) thChk.checked = false;
    renderDownloadsTable();
    updateDownloadsPlanButton();

    if (postOrganizeInfo) {
      const moved = postOrganizeInfo.moved || 0;
      const failed = postOrganizeInfo.failed || 0;
      const remainCount = res.total_files !== undefined ? res.total_files : (res.items || []).length;
      let msg = uiText("web_detail_444", "정리가 완료되었습니다. ({p1}개 이동 성공)", { p1: (moved) });
      if (postOrganizeInfo.operation) {
        const copied = postOrganizeInfo.copied || 0;
        msg = uiText("web_detail_445", "복사 {p1}개 · 이동 {p2}개 · 중복 건너뜀 {p3}개 · 차단/실패 {p4}개", { p1: (copied), p2: (moved), p3: (postOrganizeInfo.skipped), p4: (failed) });
        if (failed && postOrganizeInfo.errors.length) {
          msg += `\n${postOrganizeInfo.errors.slice(0, 3).join('\n')}`;
        }
      } else if (postOrganizeInfo.history_summary) {
        const counts = postOrganizeInfo.history_summary.counts;
        if (failed > 0) msg += uiText("web_detail_446", "\n보호 {p1}개 · 건너뜀 {p2}개 · 실패 {p3}개", { p1: (counts['보호']), p2: (counts['건너뜀']), p3: (counts['실패']) });
      } else if (failed > 0) {
        msg += uiText("web_detail_450", " (실패: {p1}개)", { p1: (failed) });
      }
      msg += uiText("web_detail_451", "\n현재 남아 있는 파일은 {p1}개입니다.", { p1: (remainCount) });
      alert(msg);
    }
  }).catch((err) => {
    if (!downloadsScopeMatches(scope)) return;
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; color: var(--danger-color); padding: 30px;">${escapeHtml(uiText("markup_452_1", "폴더 분석 실패: "))}${escapeHtml(String(err))}</td></tr>`;
    }
    alert(uiText("web_174", "폴더 분석 오류: {p1}", { p1: (err) }));
  }).finally(() => {
    isDownloadsScanning = false;
    updateDownloadsPlanButton();
    if (btnScan) {
      btnScan.disabled = false;
      btnScan.innerText = uiText("web_175", "폴더 분석");
    }
  });
}

function onDownloadsCardClick(category) {
  const catSel = document.getElementById('dl-filter-cat');
  if (!catSel) return;
  if (catSel.value === category) {
    catSel.value = 'ALL';
  } else {
    catSel.value = category;
  }
  renderDownloadsTable();
}

function updateDownloadsCardHighlights(catFilter) {
  const cards = {
    '문서': document.getElementById('dl-card-doc'),
    '이미지': document.getElementById('dl-card-img'),
    '압축파일': document.getElementById('dl-card-zip'),
    '설치·실행파일': document.getElementById('dl-card-exe'),
  };
  Object.keys(cards).forEach((k) => {
    const el = cards[k];
    if (el) {
      if (k === catFilter) {
        el.style.border = '2px solid var(--primary)';
        el.style.boxShadow = '0 0 0 1px var(--primary)';
        el.style.background = 'var(--primary-light)';
      } else {
        el.style.border = '';
        el.style.boxShadow = '';
        el.style.background = '';
      }
    }
  });

  const chips = {
    '미디어(영상·음성)': document.getElementById('dl-chip-media'),
    '개발·데이터': document.getElementById('dl-chip-dev'),
    '기타': document.getElementById('dl-chip-etc'),
  };
  Object.keys(chips).forEach((k) => {
    const el = chips[k];
    if (el) {
      if (k === catFilter) {
        el.style.background = 'var(--primary)';
        el.style.color = 'var(--on-primary)';
        el.style.fontWeight = '700';
      } else {
        el.style.background = 'var(--card-bg)';
        el.style.color = '';
        el.style.fontWeight = 'normal';
      }
    }
  });
}

function updateDownloadsPlanButton() {
  const count = downloadsSelectedItems.size;
  const btn = document.getElementById('btn-dl-plan');
  const hint = document.getElementById('dl-select-hint');
  const thChk = document.getElementById('dl-th-chk');
  const collecting = readDownloadsScope().collection !== null;
  document.getElementById('dl-collect-options').disabled = downloadsMoving;
  for (const id of ['dl-folder-input', 'btn-dl-folder', 'dl-include-subfolders', 'dl-classification', 'dl-photo-mtime']) {
    document.getElementById(id).disabled = downloadsMoving;
  }

  if (btn) {
    if (downloadsScanData && downloadsScanData.is_cloud_sync) {
      btn.disabled = true;
      btn.innerText = uiText("web_176", "🛡️ 클라우드 동기화 보호 (이동 차단)");
      btn.title = uiText("web_177", "클라우드 동기화 폴더는 원격 데이터 손실 방지를 위해 파일 이동이 안전하게 차단됩니다.");
    } else {
      btn.disabled = count === 0 || downloadsMoving || downloadsPreviewBusy || isDownloadsScanning;
      btn.innerText = downloadsMoving ? uiText("web_178", "파일 처리 중…") : downloadsPreviewBusy ? uiText("web_179", "계획 확인 중…")
        : uiText("web_180", "선택한 파일({p1}개) {p2} 계획 미리보기", { p1: (count), p2: (collecting ? uiText("web_detail_467", "모으기") : uiText("web_detail_468", "이동")) });
      btn.title = count > 0 ? '' : uiText("web_181", "목록에서 처리할 파일을 먼저 선택하세요.");
    }
  }
  if (hint) {
    if (downloadsScanData && downloadsScanData.is_cloud_sync) {
      hint.style.display = 'inline';
      hint.innerHTML = `🛡️ <strong>${escapeHtml(uiText("markup_470_1", "보호 상태:"))}</strong> ${escapeHtml(uiText("markup_470_2", "클라우드 동기화 경로의 파일은 데이터 유실 방지를 위해 이동 정리가 차단됩니다."))}`;
    } else {
      hint.style.display = count === 0 ? 'inline' : 'none';
      hint.innerHTML = `💡 <strong>${escapeHtml(uiText("markup_471_1", "안내:"))}</strong> ${escapeHtml(uiText("markup_471_2", "아래 목록에서 처리할 파일을 선택하면 계획을 미리 볼 수 있습니다."))}`;
    }
  }

  // Update table header checkbox state if applicable
  if (thChk && downloadsScanData && downloadsScanData.items) {
    const catFilter = document.getElementById('dl-filter-cat')?.value || 'ALL';
    let currentItems = downloadsScanData.items;
    if (catFilter !== 'ALL') {
      currentItems = currentItems.filter((it) => downloadsCategoryMatches(it, catFilter));
    }
    if (currentItems.length > 0) {
      thChk.checked = currentItems.every((it) => downloadsSelectedItems.has(it.path));
    } else {
      thChk.checked = false;
    }
  }
}

function downloadsCategoryMatches(item, category) {
  return item.category === category || item.major_category === category;
}

function downloadsPhotoDateLabel(item) {
  return item.date_basis
    ? `<div style="font-size: 11px;">${escapeHtml(item.photo_date || uiText("web_detail_472", "미확인"))} · ${escapeHtml(item.date_basis)}</div>`
    : '';
}

function selectDownloadsAll() {
  if (!downloadsScanData || !downloadsScanData.items) return;
  const catFilter = document.getElementById('dl-filter-cat')?.value || 'ALL';
  let items = downloadsScanData.items;
  if (catFilter !== 'ALL') {
    items = items.filter((it) => downloadsCategoryMatches(it, catFilter));
  }
  items.forEach((it) => downloadsSelectedItems.add(it.path));
  renderDownloadsTable();
  updateDownloadsPlanButton();
}

function clearDownloadsSelection() {
  if (!downloadsScanData || !downloadsScanData.items) {
    downloadsSelectedItems.clear();
    updateDownloadsPlanButton();
    return;
  }
  const catFilter = document.getElementById('dl-filter-cat')?.value || 'ALL';
  if (catFilter === 'ALL') {
    downloadsSelectedItems.clear();
  } else {
    downloadsScanData.items.forEach((it) => {
      if (downloadsCategoryMatches(it, catFilter)) downloadsSelectedItems.delete(it.path);
    });
  }
  renderDownloadsTable();
  updateDownloadsPlanButton();
}

function renderDownloadsTable() {
  if (!downloadsScanData) return;
  const tbody = document.getElementById('dl-tbody');
  tbody.innerHTML = '';

  const catFilter = document.getElementById('dl-filter-cat').value;
  const sortOpt = document.getElementById('dl-sort-opt').value;

  updateDownloadsCardHighlights(catFilter);

  let items = [...(downloadsScanData.items || [])];

  if (catFilter !== 'ALL') {
    items = items.filter((it) => downloadsCategoryMatches(it, catFilter));
  }

  // Sorting
  if (sortOpt === 'size_desc') {
    items.sort((a, b) => b.size - a.size);
  } else if (sortOpt === 'time_desc') {
    items.sort((a, b) => b.mtime - a.mtime);
  } else if (sortOpt === 'time_asc') {
    items.sort((a, b) => a.mtime - b.mtime);
  } else {
    items.sort((a, b) => a.filename.localeCompare(b.filename));
  }

  const totalAll = downloadsScanData.items ? downloadsScanData.items.length : 0;
  if (catFilter === 'ALL') {
    document.getElementById('dl-summary-badge').innerText = uiText("web_182", "(총 {p1}개 파일)", { p1: (totalAll) });
  } else {
    document.getElementById('dl-summary-badge').innerText = uiText("web_183", "({p1} {p2}개 표시 중 / 전체 {p3}개)", { p1: uiLabel(catFilter), p2: items.length, p3: totalAll });
  }

  if (items.length === 0) {
    const emptyMsg = catFilter === 'ALL'
      ? uiText("web_detail_475", "정리할 파일이 없습니다.")
      : uiText("web_detail_476", "해당 카테고리({p1})에 파일이 없습니다.", { p1: uiLabel(catFilter) });
    tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; color: var(--text-muted); padding: 30px;">${emptyMsg}</td></tr>`;
    updateDownloadsPlanButton();
    return;
  }

  items.forEach((it) => {
    const tr = document.createElement('tr');
    const isChecked = downloadsSelectedItems.has(it.path);
    const isExec = isBlockedExecutable(it.filename);
    const fileHtml = isExec
      ? `<strong>${escapeHtml(it.filename)}</strong> <span class="badge badge-review" style="font-size: 11px; margin-left: 4px;" title="${escapeHtml(uiText("markup_477_1", "보안을 위해 직접 실행이 차단되었습니다. [📁 위치]로 안전하게 확인하세요."))}">${escapeHtml(uiText("markup_477_2", "⚠️ 실행 차단"))}</span>`
      : `<a href="javascript:void(0)" class="file-open-link" data-path="${escapeHtml(it.path)}" onclick="openDownloadItem(this.dataset.path)" title="${escapeHtml(uiText("markup_478_1", "기본 연결 프로그램으로 열기"))}"><strong>${escapeHtml(it.filename)}</strong></a>`;
    const locationHtml = it.relative_path && it.relative_path !== it.filename
      ? `<div style="font-size: 11px; overflow-wrap: anywhere;">${escapeHtml(it.relative_path)}</div>` : '';

    tr.innerHTML = `
      <td style="text-align: center;">
        <input type="checkbox" data-path="${escapeHtml(it.path)}" ${isChecked ? 'checked' : ''} onchange="onDownloadsRowCheck(this.dataset.path, this.checked)">
      </td>
      <td><span class="badge badge-primary">${escapeHtml(uiLabel(it.category))}</span>${downloadsPhotoDateLabel(it)}</td>
      <td title="${escapeHtml(it.path)}">${fileHtml}${locationHtml}</td>
      <td style="text-align: right;">${escapeHtml(it.size_str)}</td>
      <td style="text-align: center; color: var(--text-muted);">${escapeHtml(it.mtime_str)}</td>
      <td style="text-align: center;">
        <button class="btn btn-xs btn-outline" data-path="${escapeHtml(it.path)}" onclick="revealDownloadItem(this.dataset.path)" title="${escapeHtml(uiText("markup_479_1", "파일 탐색기에서 위치 열기"))}">${escapeHtml(uiText("markup_479_2", "📁 위치"))}</button>
      </td>
    `;
    tbody.appendChild(tr);
  });
  updateDownloadsPlanButton();
}

const BLOCKED_EXTENSIONS = new Set([
  'exe', 'msi', 'bat', 'cmd', 'ps1', 'psm1', 'psd1',
  'vbs', 'vbe', 'js', 'jse', 'wsf', 'wsh', 'msc',
  'scr', 'com', 'pif', 'hta', 'cpl', 'jar', 'py',
  'pyw', 'reg', 'dll', 'sys', 'drv', 'appx', 'msix',
  'deb', 'rpm', 'apk', 'sh', 'bash'
]);

function isBlockedExecutable(filename) {
  if (!filename) return false;
  const parts = filename.split('.');
  if (parts.length <= 1) return false;
  const ext = parts.pop().toLowerCase();
  return BLOCKED_EXTENSIONS.has(ext);
}

function openDownloadItem(path) {
  if (!path) return;
  if (!ensureApiReady(uiText("web_184", "파일 열기"))) return;
  pywebview.api.open_download_file(path).then((res) => {
    if (res.blocked) {
      if (confirm(uiText("web_185", "[보안 정책 실행 차단]\n{p1}\n\n파일이 위치한 폴더를 탐색기에서 확인하시겠습니까?", { p1: (res.error) }))) {
        revealDownloadItem(path);
      }
    } else if (!res.success) {
      alert(uiText("web_186", "파일 열기 실패: {p1}", { p1: (res.error) }));
    }
  }).catch((err) => {
    alert(uiText("web_187", "파일 열기 처리 오류: {p1}", { p1: (err) }));
  });
}

function revealDownloadItem(path) {
  if (!path) return;
  if (!ensureApiReady(uiText("web_188", "파일 위치 열기"))) return;
  pywebview.api.reveal_download_location(path).then((res) => {
    if (!res.success) {
      alert(uiText("web_189", "위치 열기 실패: {p1}", { p1: (res.error) }));
    }
  }).catch((err) => {
    alert(uiText("web_190", "위치 열기 처리 오류: {p1}", { p1: (err) }));
  });
}

function onDownloadsRowCheck(path, checked) {
  if (checked) downloadsSelectedItems.add(path);
  else downloadsSelectedItems.delete(path);
  updateDownloadsPlanButton();
}

function onDownloadsHeaderCheck(cb) {
  if (!downloadsScanData) return;
  const catFilter = document.getElementById('dl-filter-cat')?.value || 'ALL';
  let items = downloadsScanData.items || [];
  if (catFilter !== 'ALL') {
    items = items.filter((it) => downloadsCategoryMatches(it, catFilter));
  }
  items.forEach((it) => {
    if (cb.checked) downloadsSelectedItems.add(it.path);
    else downloadsSelectedItems.delete(it.path);
  });
  renderDownloadsTable();
  updateDownloadsPlanButton();
}

function openDownloadsPlanModal() {
  if (isDownloadsScanning || downloadsPreviewBusy || downloadsMoving) return;
  if (!downloadsScopeMatches(downloadsScanScope)) return onDownloadsScopeChanged();
  if (downloadsSelectedItems.size === 0) return alert(uiText("web_191", "정리할 파일을 선택하세요."));
  if (downloadsScanData && downloadsScanData.is_cloud_sync) {
    return alert(uiText("web_192", "클라우드 동기화 경로의 파일은 데이터 유실 방지를 위해 이동 정리가 안전하게 차단됩니다."));
  }

  const folder = document.getElementById('dl-folder-input').value.trim();
  const selectedPaths = Array.from(downloadsSelectedItems);
  const scanned = downloadsScanData;
  const scope = downloadsScanScope;
  downloadsPreviewBusy = true;
  updateDownloadsPlanButton();

  pywebview.api.preview_organization(folder, selectedPaths).then((plan) => {
    if (scanned !== downloadsScanData || isDownloadsScanning || !downloadsScopeMatches(scope) ||
        selectedPaths.length !== downloadsSelectedItems.size ||
        !selectedPaths.every((path) => downloadsSelectedItems.has(path))) return;
    if (plan.error) return alert(plan.error);
    downloadsPlanData = plan;
    const operation = scope.collection?.operation === 'COPY' ? uiText("web_detail_489", "복사") : uiText("web_detail_490", "이동");
    document.getElementById('modal-dl-title').textContent = uiText("web_193", "📋 1단계: {p1} — {p2} 계획 미리보기", { p1: (scope.collection ? uiText("web_detail_492", "파일 모으기") : uiText("web_detail_493", "스마트 파일 정리")), p2: (operation) });
    document.getElementById('modal-dl-note').textContent = scope.collection
      ? uiText("web_194", "같은 내용의 파일은 건너뜁니다. 다른 내용의 파일이 같은 목적지를 사용하면 해당 경로를 차단합니다.")
      : uiText("web_195", "같은 이름의 파일이 목적지에 있으면 '(1)', '(2)' 번호를 붙입니다.");
    document.getElementById('modal-dl-count').innerText = plan.length;
    const tbody = document.getElementById('modal-dl-tbody');
    tbody.innerHTML = '';

    let hasCloud = false;
    plan.forEach((item) => {
      const tr = document.createElement('tr');
      let statusBadge = ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_496_1", "정상")) + "</span>");
      if (item.is_cloud_sync) {
        statusBadge = ("<span class=\"badge badge-danger\">" + escapeHtml(uiText("markup_497_1", "클라우드 보호 (차단)")) + "</span>");
        hasCloud = true;
      } else if (item.duplicate) {
        statusBadge = `<span class="badge badge-review">${escapeHtml(uiText("markup_498_1", "중복 · 건너뜀"))}</span> ${escapeHtml(item.user_protection_reason)}`;
      } else if (item.user_protection_reason) {
        statusBadge = `<span class="badge badge-danger">${escapeHtml(item.user_protection_reason)}</span>`;
      } else if (item.is_conflict) {
        statusBadge = ("<span class=\"badge badge-review\">" + escapeHtml(uiText("markup_499_1", "충돌 감지 (1) 자동 부여")) + "</span>");
      }
      if (item.destination_missing) {
        statusBadge += (" <span class=\"badge badge-review\">" + escapeHtml(uiText("markup_500_1", "승인 후 폴더 생성")) + "</span>");
      }
      tr.innerHTML = `
        <td title="${escapeHtml(item.source_path)}"><strong>${escapeHtml(item.filename)}</strong>${scope.recursive || scope.collection
          ? `<div style="font-size: 11px; overflow-wrap: anywhere;">${escapeHtml(item.source_path)}</div>` : ''}</td>
        <td><span class="badge badge-neutral">${escapeHtml(uiLabel(item.category))}</span>${downloadsPhotoDateLabel(item)}</td>
        <td title="${escapeHtml(item.target_path)}" style="font-size: 11px; overflow-wrap: anywhere;">${escapeHtml(item.target_path)}</td>
        <td>${statusBadge}</td>
      `;
      tbody.appendChild(tr);
    });

    const confirmBtn = document.querySelector('#dl-plan-modal .btn-success');
    if (confirmBtn) {
      confirmBtn.disabled = hasCloud || plan.every((item) => item.user_protection_reason && !item.duplicate);
      confirmBtn.textContent = uiText("web_196", "✅ 2단계: 최종 승인 및 파일 {p1} 실행", { p1: (operation) });
      if (hasCloud) confirmBtn.title = uiText("web_197", "클라우드 동기화 파일이 포함되어 있어 이동할 수 없습니다.");
      else confirmBtn.title = '';
    }

    document.getElementById('dl-plan-modal').style.display = 'flex';
  }).catch((err) => alert(uiText("web_198", "이동 계획을 불러올 수 없습니다. {p1}", { p1: (err) }))).finally(() => {
    downloadsPreviewBusy = false;
    updateDownloadsPlanButton();
  });
}

function closeDownloadsPlanModal() {
  downloadsPlanData = null;
  document.getElementById('dl-plan-modal').style.display = 'none';
}

function confirmExecuteDownloadsPlan() {
  if (downloadsMoving || !downloadsPlanData || downloadsPlanData.length === 0) return;
  if (!downloadsScopeMatches(downloadsScanScope)) return onDownloadsScopeChanged();
  if (downloadsPlanData.some((it) => it.is_cloud_sync)) {
    return alert(uiText("web_199", "클라우드 동기화 보호 파일은 안전을 위해 이동할 수 없습니다."));
  }

  const folderInput = document.getElementById('dl-folder-input');
  const targetFolder = folderInput ? folderInput.value.trim() : '';
  const approvedPlan = downloadsPlanData;
  const operation = downloadsScanScope.collection?.operation === 'COPY' ? uiText("web_detail_505", "복사") : uiText("web_detail_506", "이동");
  downloadsMoving = true;
  closeDownloadsPlanModal();
  updateDownloadsPlanButton();
  document.getElementById('btn-dl-scan').disabled = true;

  const tbody = document.getElementById('dl-tbody');
  if (tbody) {
    tbody.innerHTML = `
      <tr>
        <td colspan="7" style="text-align: center; padding: 35px;">
          <div class="progress-bar-indeterminate" style="margin: 0 auto 12px; max-width: 320px;"></div>
          <div style="font-size: 13px; color: var(--navy); font-weight: 600;"><span class="ui-spinner"></span> ${escapeHtml(uiText("markup_507_1", "파일 "))}${operation}${escapeHtml(uiText("markup_507_2", " 작업 진행 중입니다..."))}</div>
        </td>
      </tr>
    `;
  }

  pywebview.api.execute_organization(approvedPlan).then((res) => {
    downloadsMoving = false;
    if (res.error) {
      alert(res.error);
      if (tbody) renderDownloadsTable();
      return;
    }
    showCleanupHistoryResult(res);
    scanDownloadsAction(res, targetFolder);
  }).catch((err) => {
    downloadsMoving = false;
    alert(uiText("web_200", "파일 정리 중 오류 발생: {p1}", { p1: (err) }));
    if (tbody) renderDownloadsTable();
  }).finally(() => {
    if (!isDownloadsScanning) document.getElementById('btn-dl-scan').disabled = false;
    updateDownloadsPlanButton();
  });
}

// -------------------------------------------------------------
// 5. View 4: 중복 파일 탐색 (비동기 실시간 진행률)
// -------------------------------------------------------------
function showDuplicateMetrics(result, cleanable) {
  document.getElementById('dup-metric-groups').textContent = result?.group_count.toLocaleString() ?? '—';
  document.getElementById('dup-metric-copies').textContent = cleanable?.toLocaleString() ?? '—';
  document.getElementById('dup-metric-size').textContent = result?.reclaimable ?? '—';
}

function onDupFolderChanged() {
  recyclePreviews.delete('duplicates');
  duplicateSelectedPaths.clear();
  duplicatesScanData = null;
  const tbody = document.getElementById('dup-tbody');
  if (tbody) {
    tbody.innerHTML = ("<tr><td colspan=\"5\" style=\"text-align: center; color: var(--text-muted); padding: 30px;\">" + escapeHtml(uiText("markup_509_1", "폴더를 선택하고 [중복 파일 탐색]을 누르세요.")) + "</td></tr>");
  }
  const summary = document.getElementById('dup-summary-txt');
  if (summary) summary.innerText = '';
  showDuplicateMetrics();
  const btnAuto = document.getElementById('btn-dup-auto');
  if (btnAuto) btnAuto.disabled = true;
  const cloudNotice = document.getElementById('dup-cloud-notice');
  if (cloudNotice) cloudNotice.style.display = 'none';
  updateDupDeleteButton();
}

function scanDuplicatesAction() {
  if (recycleBusy) return;
  recyclePreviews.delete('duplicates');
  if (!ensureApiReady(uiText("web_201", "중복 파일 탐색"))) return;
  const folder = document.getElementById('dup-folder-input').value.trim();
  const mode = document.getElementById('dup-mode-select').value;
  if (!folder) return alert(uiText("web_202", "검사 대상 폴더를 지정하세요."));

  // 새 검사 시작 시 이전 선택 상태 및 데이터 초기화
  onDupFolderChanged();

  const btnScan = document.getElementById('btn-dup-scan');
  const btnCancel = document.getElementById('btn-dup-cancel');
  const progBox = document.getElementById('dup-progress-box');
  const progBar = document.getElementById('dup-progress-bar');
  const stageLbl = document.getElementById('dup-stage-lbl');
  const statsLbl = document.getElementById('dup-stats-lbl');
  const pathLbl = document.getElementById('dup-path-lbl');

  btnScan.disabled = true;
  btnCancel.style.display = 'inline-block';
  btnCancel.disabled = false;
  progBox.style.display = 'block';
  setScanMeter(progBar, 'indeterminate');
  stageLbl.innerText = uiText("web_203", "중복 파일 탐색 시작 중...");
  statsLbl.innerText = uiText("web_204", "준비 중");
  pathLbl.innerText = uiText("web_205", "대상 폴더 순회 및 파일 크기 분류 준비 중...");
  setGlobalStatus(uiText("web_detail_515", "중복 파일 탐색 진행 중…"), 'working');

  pywebview.api.start_duplicates_scan(folder, mode)
    .then((started) => {
      if (!started) {
        alert(uiText("web_206", "이미 중복 파일 탐색이 진행 중입니다."));
        return;
      }
      if (dupTimer) clearInterval(dupTimer);
      dupTimer = setInterval(pollDuplicatesProgress, 300);
    })
    .catch((err) => {
      console.error(err);
      alert(uiText("web_detail_517", "중복 파일 탐색 시작 중 오류가 발생했습니다: ") + err);
      btnScan.disabled = false;
      btnCancel.disabled = true;
      progBox.style.display = 'none';
      document.getElementById('global-status-txt').innerText = uiText("web_207", "준비 완료");
    });
}

function cancelDuplicatesAction() {
  pywebview.api.cancel_duplicates_scan().then(() => {
    document.getElementById('dup-stage-lbl').innerText = uiText("web_208", "중복 파일 탐색 취소 요청 중...");
    document.getElementById('dup-path-lbl').innerText = uiText("web_209", "안전하게 검사를 중단하고 있습니다.");
    document.getElementById('global-status-txt').innerText = uiText("web_210", "⏹️ 중복 탐색 취소 중...");
  });
}

function pollDuplicatesProgress() {
  pywebview.api.get_duplicates_progress().then((prog) => {
    const btnScan = document.getElementById('btn-dup-scan');
    const btnCancel = document.getElementById('btn-dup-cancel');
    const progBox = document.getElementById('dup-progress-box');
    const progBar = document.getElementById('dup-progress-bar');
    const stageLbl = document.getElementById('dup-stage-lbl');
    const statsLbl = document.getElementById('dup-stats-lbl');
    const pathLbl = document.getElementById('dup-path-lbl');

    if (prog.busy) {
      stageLbl.innerText = prog.stage || uiText("web_211", "분석 중...");
      const isDeterminate = prog.total > 0 && prog.stage && (prog.stage.includes('부분 해시') || prog.stage.includes('SHA-256'));
      if (isDeterminate) {
        const pct = Math.min(100, Math.round((prog.processed / prog.total) * 100));
        statsLbl.innerText = `${pct}% (${prog.processed.toLocaleString()}/${prog.total.toLocaleString()})`;
        setScanMeter(progBar, 'measured', pct);
      } else {
        statsLbl.innerText = uiText("web_212", "탐색: {p1}개", { p1: ((prog.processed || 0).toLocaleString()) });
        setScanMeter(progBar, 'indeterminate');
      }
      pathLbl.innerText = prog.current_path || uiText("web_213", "진행 중...");
    } else {
      if (dupTimer) {
        clearInterval(dupTimer);
        dupTimer = null;
      }
      btnScan.disabled = false;
      btnCancel.disabled = true;
      setScanMeter(progBar, prog.error ? 'error' : prog.cancelled ? 'cancelled' : 'complete',
        prog.error || prog.cancelled ? null : 100);
      statsLbl.innerText = prog.error ? uiText("web_214", "오류") : prog.cancelled ? uiText("web_215", "취소됨") : uiText("web_216", "완료");
      stageLbl.innerText = prog.error ? uiText("web_217", "중복 분석 오류") : prog.cancelled ? uiText("web_218", "검사가 취소되었습니다.") : uiText("web_219", "중복 분석 완료");
      pathLbl.innerText = prog.error || (prog.cancelled ? uiText("web_220", "사용자에 의해 작업이 중단되었습니다.") : uiText("web_221", "결과를 표에 표시합니다."));
      setGlobalStatus(stageLbl.innerText, prog.error ? 'error' : prog.cancelled ? 'warning' : 'success', 4000);

      // 결과 가져오기
      return pywebview.api.get_duplicates_results().then((res) => {
        duplicatesScanData = res;
        renderDuplicatesTable(false, Boolean(prog.cancelled));
      });
    }
  }).catch((err) => {
    console.error('pollDuplicatesProgress error:', err);
  });
}

function renderDuplicatesTable(preserveSelection = false, isCancelled = false) {
  if (!duplicatesScanData) return;
  const res = duplicatesScanData;

  const cleanable = res.cleanable_count !== undefined ? res.cleanable_count : (res.dup_count - res.group_count);
  const protText = res.protected_count ? uiText("web_detail_534", " (보호 {p1}개 제외)", { p1: (res.protected_count) }) : '';
  showDuplicateMetrics(res, cleanable);
  document.getElementById('dup-summary-txt').innerText = isCancelled ? uiText("web_222", "취소된 탐색 결과") : protText.trim();

  // Update cloud notice and auto button
  const cloudNotice = document.getElementById('dup-cloud-notice');
  const btnAuto = document.getElementById('btn-dup-auto');
  if (btnAuto) {
    btnAuto.disabled = (cleanable === 0);
  }

  if (cloudNotice) {
    if (cleanable === 0 && res.protected_count > 0) {
      cloudNotice.style.display = 'block';
      cloudNotice.innerHTML = `🛡️ <strong>${escapeHtml(uiText("markup_536_1", "클라우드 동기화 보호 적용 중:"))}</strong> ${escapeHtml(uiText("markup_536_2", "탐색된 중복 파일 "))}${res.protected_count}${escapeHtml(uiText("markup_536_3", "개가 모두 OneDrive 또는 시스템 보호 정책에 해당하여 사본 자동 선택이 차단되었습니다. 클라우드 원본 유실 방지를 위한 정상 안전 동작입니다. (로컬 일반 폴더 검사 시 정상 선택 가능)"))}`;
    } else if (cleanable === 0 && res.group_count > 0) {
      cloudNotice.style.display = 'block';
      cloudNotice.innerHTML = ("ℹ️ <strong>" + escapeHtml(uiText("markup_537_1", "정리 가능 사본 없음:")) + "</strong> " + escapeHtml(uiText("markup_537_2", "보존 원본을 제외하고 정리할 수 있는 로컬 사본 파일이 없습니다.")) + "");
    } else {
      cloudNotice.style.display = 'none';
    }
  }

  const tbody = document.getElementById('dup-tbody');
  if (!tbody) return;
  tbody.innerHTML = '';

  if (!res.items || res.items.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" style="text-align: center; color: var(--text-muted); padding: 30px;">${isCancelled ? uiText("web_detail_538", "검사가 취소되었습니다.") : uiText("web_detail_539", "중복 파일이 없습니다.")}</td></tr>`;
    duplicateSelectedPaths.clear();
    updateDupDeleteButton();
    return;
  }

  if (!preserveSelection) {
    // 34번 원칙: 검사 완료 후 기본 선택은 0개이며, 사용자가 직접 체크하거나 [사본만 자동 선택]을 눌러야 선택됨
    duplicateSelectedPaths.clear();
  } else {
    // 재렌더링 시 기존 사용자 선택 및 해제 상태를 보존하되, 클라우드/보호 대상은 언제나 엄격히 제외
    res.items.forEach((it) => {
      const isCloud = it.is_cloud_sync || it.is_protected;
      if (isCloud) {
        duplicateSelectedPaths.delete(it.path);
      }
    });
  }

  // 대량 데이터 렌더링 시 DOM 리플로우 최소화를 위해 DocumentFragment 사용
  const fragment = document.createDocumentFragment();

  res.items.forEach((it, idx) => {
    const tr = document.createElement('tr');
    const isCloud = it.is_cloud_sync || it.is_protected;
    const isKeep = it.is_keep || isCloud;

    let recBadge;
    if (isCloud) {
      recBadge = `<span class="badge badge-neutral" style="color: var(--text-dim);" title="${escapeHtml(it.protection_reason)}">${escapeHtml(uiText("markup_540_1", "🛡️ 클라우드 동기화 보호"))}</span><br><span style="font-size: 11px; color: var(--text-muted);">${escapeHtml(it.protection_reason || uiText("web_detail_541", "동기화 보호 (선택 불가)"))}</span>`;
    } else if (isKeep) {
      recBadge = ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_542_1", "추천 원본 (보존)")) + "</span>");
    } else {
      recBadge = ("<span class=\"badge badge-review\">" + escapeHtml(uiText("markup_543_1", "중복 사본 (정리 대상)")) + "</span>");
    }

    const chkDisabled = isCloud ? 'disabled' : '';
    const chkChecked = (!isCloud && duplicateSelectedPaths.has(it.path)) ? 'checked' : '';

    tr.innerHTML = `
      <td style="text-align: center;">
        <input type="checkbox" id="dup-chk-${idx}" data-index="${idx}" data-path="${escapeHtml(it.path)}" ${chkChecked} ${chkDisabled} onchange="onDupCheck(this.dataset.path, this.checked)">
      </td>
      <td><strong>${escapeHtml(it.group)}</strong></td>
      <td title="${escapeHtml(it.path)}">
        <strong>${escapeHtml(it.name)}</strong><br>
        <span style="font-size: 11px; color: var(--text-muted);">${escapeHtml(it.path)}</span>
      </td>
      <td style="text-align: right;">${escapeHtml(it.size)}</td>
      <td>${recBadge}</td>
    `;
    fragment.appendChild(tr);
  });

  tbody.appendChild(fragment);
  updateDupDeleteButton();
}

function onDupCheck(path, checked) {
  if (checked) {
    const item = duplicatesScanData?.items?.find((it) => it.path === path);
    if (item && (item.is_cloud_sync || item.is_protected)) {
      return;
    }
    duplicateSelectedPaths.add(path);
  } else {
    duplicateSelectedPaths.delete(path);
  }
  updateDupDeleteButton();
}

function selectOnlyDuplicateCopies() {
  if (!duplicatesScanData) return;
  duplicateSelectedPaths.clear();
  (duplicatesScanData.items || []).forEach((it) => {
    const isProtected = it.is_cloud_sync || it.is_protected;
    const isCopy = !it.is_keep && !isProtected;
    if (isCopy) {
      duplicateSelectedPaths.add(it.path);
    }
  });

  // Rapidly update visible DOM checkboxes without per-element getElementById overhead
  const cbs = document.querySelectorAll('#dup-tbody input[type="checkbox"]');
  cbs.forEach((cb) => {
    cb.checked = duplicateSelectedPaths.has(cb.dataset.path);
  });
  updateDupDeleteButton();
}

function clearDupSelection() {
  duplicateSelectedPaths.clear();
  const cbs = document.querySelectorAll('#dup-tbody input[type="checkbox"]');
  cbs.forEach((cb) => {
    cb.checked = false;
  });
  updateDupDeleteButton();
}

function updateDupDeleteButton() {
  const count = duplicateSelectedPaths.size;
  const btn = document.getElementById('btn-del-dup');
  if (btn) {
    btn.disabled = recycleBusy || count === 0;
    btn.innerText = recycleBusy ? uiText("web_223", "휴지통 이동 확인 중…") : uiText("web_224", "🗑️ 선택 사본({p1}개) 휴지통 이동", { p1: (count) });
  }
  const dryBtn = document.getElementById('btn-dry-run-dup');
  if (dryBtn) {
    dryBtn.disabled = count === 0;
  }
  const clearBtn = document.getElementById('btn-dup-clear');
  if (clearBtn) {
    clearBtn.disabled = count === 0;
  }
}

function deleteSelectedDuplicates() {
  if (duplicateSelectedPaths.size === 0) return;
  const paths = Array.from(duplicateSelectedPaths);

  runPlannedRecycle('duplicates', paths, pywebview.api.simulate_duplicates_cleanup, pywebview.api.delete_duplicates_safe,
    uiText("web_detail_546", "선택한 중복 사본 {p1}개를 Windows 휴지통으로 이동하시겠습니까?", { p1: (paths.length) })).then((res) => {
    if (!res) return;
    showCleanupHistoryResult(res);
    if (!res.success) {
      return alert(uiText("web_225", "[안전 차단]\n{p1}", { p1: (res.error) }));
    }
    alert(res.history_summary ? cleanupCountText(res.history_summary.counts)
      : uiText("web_226", "{p1}개 중복 사본이 안전하게 휴지통으로 이동되었습니다.", { p1: (res.deleted) }));
    scanDuplicatesAction();
  });
}

// -------------------------------------------------------------
// 6. View 5: 사진·동영상 관리 (유사 사진 비동기 실시간 진행률)
// -------------------------------------------------------------
function scanSimilarPhotosAction() {
  if (recycleBusy) return;
  if (!ensureApiReady(uiText("web_227", "유사 사진 탐색"))) return;
  const folder = document.getElementById('photo-folder-input').value.trim();
  const threshold = parseInt(document.getElementById('photo-threshold-select').value, 10);
  const rotation = document.getElementById('photo-include-rotations');
  if (!folder) return alert(uiText("web_228", "사진 폴더를 지정하세요."));

  const btnScan = document.getElementById('btn-photo-scan');
  const btnCancel = document.getElementById('btn-photo-cancel');
  const progBox = document.getElementById('photo-progress-box');
  const progBar = document.getElementById('photo-progress-bar');
  const stageLbl = document.getElementById('photo-stage-lbl');
  const statsLbl = document.getElementById('photo-stats-lbl');
  const pathLbl = document.getElementById('photo-path-lbl');

  btnScan.disabled = true;
  rotation.disabled = true;
  btnCancel.style.display = 'inline-block';
  btnCancel.disabled = false;
  progBox.style.display = 'block';
  setScanMeter(progBar, 'indeterminate');
  stageLbl.innerText = uiText("web_229", "유사 사진 탐색 시작 중...");
  statsLbl.innerText = uiText("web_230", "준비 중");
  pathLbl.innerText = uiText("web_231", "대상 폴더 내 사진 파일 탐색 준비 중...");
  setGlobalStatus(uiText("web_detail_554", "유사 사진 분석 진행 중…"), 'working');

  pywebview.api.start_similar_photos_scan(folder, threshold, rotation.checked)
    .then((started) => {
      if (!started) {
        btnScan.disabled = rotation.disabled = false;
        alert(uiText("web_232", "이미 유사 사진 탐색이 진행 중입니다."));
        return;
      }
      if (photoTimer) clearInterval(photoTimer);
      photoTimer = setInterval(pollSimilarPhotosProgress, 300);
    })
    .catch((err) => {
      console.error(err);
      alert(uiText("web_detail_556", "유사 사진 탐색 시작 중 오류가 발생했습니다: ") + err);
      btnScan.disabled = false;
      rotation.disabled = false;
      btnCancel.disabled = true;
      progBox.style.display = 'none';
      document.getElementById('global-status-txt').innerText = uiText("web_233", "준비 완료");
    });
}

function cancelSimilarPhotosAction() {
  pywebview.api.cancel_similar_photos_scan().then(() => {
    document.getElementById('photo-stage-lbl').innerText = uiText("web_234", "유사 사진 탐색 취소 요청 중...");
    document.getElementById('photo-path-lbl').innerText = uiText("web_235", "안전하게 사진 분석을 중단하고 있습니다.");
    document.getElementById('global-status-txt').innerText = uiText("web_236", "⏹️ 유사 사진 분석 취소 중...");
  });
}

function pollSimilarPhotosProgress() {
  pywebview.api.get_similar_photos_progress().then((prog) => {
    const btnScan = document.getElementById('btn-photo-scan');
    const btnCancel = document.getElementById('btn-photo-cancel');
    const progBox = document.getElementById('photo-progress-box');
    const progBar = document.getElementById('photo-progress-bar');
    const stageLbl = document.getElementById('photo-stage-lbl');
    const statsLbl = document.getElementById('photo-stats-lbl');
    const pathLbl = document.getElementById('photo-path-lbl');

    if (prog.busy) {
      stageLbl.innerText = prog.stage || uiText("web_237", "사진 분석 중...");
      statsLbl.innerText = uiText("web_238", "사진 {p1}장 분석 (총 {p2}개 파일 확인)", { p1: ((prog.processed || 0).toLocaleString()), p2: ((prog.total || 0).toLocaleString()) });
      pathLbl.innerText = prog.current_path || uiText("web_239", "지각 해시(dHash) 분석 중...");
    } else {
      if (photoTimer) {
        clearInterval(photoTimer);
        photoTimer = null;
      }
      btnScan.disabled = false;
      document.getElementById('photo-include-rotations').disabled = false;
      btnCancel.disabled = true;
      btnCancel.style.display = 'none';
      setScanMeter(progBar, prog.error ? 'error' : prog.cancelled ? 'cancelled' : 'complete',
        prog.error || prog.cancelled ? null : 100);
      statsLbl.innerText = prog.error ? uiText("web_240", "오류") : prog.cancelled ? uiText("web_241", "취소됨") : uiText("web_242", "완료");
      stageLbl.innerText = prog.error ? uiText("web_243", "유사 사진 분석 오류") : prog.cancelled ? uiText("web_244", "검사가 취소되었습니다.") : uiText("web_245", "유사 사진 분석 완료");
      pathLbl.innerText = prog.error || (prog.cancelled ? uiText("web_246", "사용자에 의해 작업이 중단되었습니다.") : uiText("web_247", "결과를 표에 표시합니다."));
      setGlobalStatus(stageLbl.innerText, prog.error ? 'error' : prog.cancelled ? 'warning' : 'success', 4000);

      // 결과 가져오기
      pywebview.api.get_similar_photos_results().then((res) => {
        similarPhotosData = res;
        renderSimilarPhotosTable(prog.cancelled);
      });
    }
  }).catch((err) => {
    console.error('pollSimilarPhotosProgress error:', err);
  });
}

function renderSimilarPhotosTable(cancelled = false) {
  if (!similarPhotosData) return;
  const res = similarPhotosData;
  const summaryEl = document.getElementById('photo-summary-txt');
  if (summaryEl) {
    const count = uiText("web_248", "({p1}개 유사 그룹 / 총 {p2}장 분석)", { p1: (res.groups ? res.groups.length : 0), p2: (res.total_images || 0) });
    const mode = res.compare_rotations
      ? uiText('photo_rotation_on', '회전 비교 켜짐')
      : uiText('photo_rotation_off', '회전 비교 꺼짐');
    summaryEl.innerText = count + ' · ' + mode;
  }

  const tbody = document.getElementById('photo-tbody');
  if (!tbody) return;
  tbody.innerHTML = '';

  if (!res.groups || res.groups.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; color: var(--text-muted); padding: 30px;">${cancelled ? uiText("web_detail_573", "검사가 취소되었습니다.") : uiText("web_detail_574", "유사한 사진이 발견되지 않았습니다.")}</td></tr>`;
    return;
  }

  res.groups.forEach((grp) => {
    grp.items.forEach((it, idx) => {
      const tr = document.createElement('tr');
      const isKeep = grp.user_keep_path ? (it.path === grp.user_keep_path) : it.is_keep;
      const recBadge = grp.user_keep_path
        ? (it.path === grp.user_keep_path ? ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_575_1", "⭐ 사용자 선택 보존")) + "</span>") : ("<span class=\"badge badge-review\">" + escapeHtml(uiText("markup_576_1", "유사 사진 (직접 확인)")) + "</span>"))
        : (it.is_keep ? ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_577_1", "보존 제안 (해상도 기준)")) + "</span>") : ("<span class=\"badge badge-review\">" + escapeHtml(uiText("markup_578_1", "유사 사진 (직접 확인)")) + "</span>"));

      tr.innerHTML = `
        <td><strong>${escapeHtml(grp.group_id)}</strong></td>
        <td title="${escapeHtml(it.path)}">${escapeHtml(it.name)}
          ${photoAlignmentText(grp, it) ? '<div>' + escapeHtml(photoAlignmentText(grp, it)) + '</div>' : ''}</td>
        <td style="text-align: center;">${escapeHtml(it.resolution)}</td>
        <td style="text-align: right;">${escapeHtml(it.size)}</td>
        <td class="photo-badge-cell" data-path="${escapeHtml(it.path)}">${recBadge}</td>
        <td style="text-align: center;">
          <button class="btn btn-outline btn-sm" onclick="comparePhotoGroup('${escapeHtml(grp.group_id)}')">${escapeHtml(uiText("markup_579_1", "대조"))}</button>
        </td>
      `;
      tbody.appendChild(tr);
    });
  });
}

function photoAlignmentText(group, item) {
  if (!similarPhotosData?.compare_rotations) return '';
  if (!group.rotation_reference) return uiText('photo_rotation_retry', '방향 기준을 다시 검색해 주세요.');
  if (group.rotation_reference === item.path) return uiText('photo_rotation_reference', '방향 기준 사진');
  if (!Number.isInteger(item.alignment_degrees)) return '';
  return uiText('photo_rotation_alignment', '{name} 기준 · 이 사진을 시계 방향 {degrees}°',
    { name: group.rotation_reference.split(/[\\/]/).pop(), degrees: item.alignment_degrees });
}

function updateMainPhotoBadges(grp) {
  if (!grp || !grp.items) return;
  grp.items.forEach((it) => {
    const cells = document.querySelectorAll(`.photo-badge-cell`);
    cells.forEach((cell) => {
      if (cell.dataset.path === it.path) {
        if (grp.user_keep_path) {
          cell.innerHTML = (it.path === grp.user_keep_path)
            ? ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_580_1", "⭐ 사용자 선택 보존")) + "</span>")
            : ("<span class=\"badge badge-review\">" + escapeHtml(uiText("markup_581_1", "유사 사진 (직접 확인)")) + "</span>");
        } else {
          cell.innerHTML = it.is_keep
            ? ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_582_1", "보존 제안 (해상도 기준)")) + "</span>")
            : ("<span class=\"badge badge-review\">" + escapeHtml(uiText("markup_583_1", "유사 사진 (직접 확인)")) + "</span>");
        }
      }
    });
  });
}

function comparePhotoGroup(groupId) {
  if (!similarPhotosData || !similarPhotosData.groups) return;
  const idx = similarPhotosData.groups.findIndex((g) => g.group_id === groupId);
  if (idx < 0) return;
  currentCompareGroupIdx = idx;
  renderPhotoCompareModalGroup();
}

function renderPhotoCompareModalGroup() {
  if (!similarPhotosData || !similarPhotosData.groups || currentCompareGroupIdx < 0) return;
  const grp = similarPhotosData.groups[currentCompareGroupIdx];
  if (!grp || !grp.items || grp.items.length < 2) return;

  const modal = document.getElementById('photo-compare-modal');
  if (!modal) return;

  // Title and nav controls
  const title = document.getElementById('photo-compare-modal-title');
  if (title) {
    title.innerText = uiText("web_249", "🔍 유사 사진 1:1 정밀 대조 (그룹 {p1} · 시각적 유사도 약 {p2}%)", { p1: (grp.group_id), p2: (grp.similarity_pct) });
  }
  const navLbl = document.getElementById('photo-modal-nav-lbl');
  if (navLbl) {
    navLbl.innerText = uiText("web_250", "그룹 {p1} / {p2}", { p1: (currentCompareGroupIdx + 1), p2: (similarPhotosData.groups.length) });
  }
  const btnPrev = document.getElementById('btn-photo-modal-prev');
  if (btnPrev) btnPrev.disabled = (currentCompareGroupIdx <= 0);
  const btnNext = document.getElementById('btn-photo-modal-next');
  if (btnNext) btnNext.disabled = (currentCompareGroupIdx >= similarPhotosData.groups.length - 1);

  // Reset highlight state
  const cardLeft = document.getElementById('photo-card-left');
  const cardRight = document.getElementById('photo-card-right');
  if (cardLeft) cardLeft.classList.remove('selected-keep');
  if (cardRight) cardRight.classList.remove('selected-keep');

  const item1 = grp.items[0];
  const item2 = grp.items[1];

  // Render Left
  const thumbLeft = document.getElementById('thumb-modal-left');
  if (thumbLeft) thumbLeft.src = '';
  if (isApiReady()) {
    pywebview.api.get_photo_thumbnail(item1.path, !!similarPhotosData.compare_rotations).then((thumb) => {
      if (thumbLeft) thumbLeft.src = thumb || '';
    });
  }

  const badgeLeft = document.getElementById('badge-modal-left');
  const metaLeft = document.getElementById('meta-modal-left');
  if (metaLeft) {
    metaLeft.innerHTML = `
      <div><strong>${escapeHtml(uiText("markup_586_1", "파일명:"))}</strong> ${escapeHtml(item1.name)}</div>
      <div><strong>${escapeHtml(uiText("markup_586_2", "해상도:"))}</strong> ${escapeHtml(item1.resolution)}</div>
      <div><strong>${escapeHtml(uiText("markup_586_3", "파일 크기:"))}</strong> ${escapeHtml(item1.size)}</div>
      ${photoAlignmentText(grp, item1) ? '<div>' + escapeHtml(photoAlignmentText(grp, item1)) + '</div>' : ''}
      <div style="font-size: 11px; color: var(--text-muted); word-break: break-all;"><strong>${escapeHtml(uiText("markup_586_4", "경로:"))}</strong> ${escapeHtml(item1.path)}</div>
    `;
  }

  // Render Right
  const thumbRight = document.getElementById('thumb-modal-right');
  if (thumbRight) thumbRight.src = '';
  if (isApiReady()) {
    pywebview.api.get_photo_thumbnail(item2.path, !!similarPhotosData.compare_rotations).then((thumb) => {
      if (thumbRight) thumbRight.src = thumb || '';
    });
  }

  const badgeRight = document.getElementById('badge-modal-right');
  const metaRight = document.getElementById('meta-modal-right');
  if (metaRight) {
    metaRight.innerHTML = `
      <div><strong>${escapeHtml(uiText("markup_587_1", "파일명:"))}</strong> ${escapeHtml(item2.name)}</div>
      <div><strong>${escapeHtml(uiText("markup_587_2", "해상도:"))}</strong> ${escapeHtml(item2.resolution)}</div>
      <div><strong>${escapeHtml(uiText("markup_587_3", "파일 크기:"))}</strong> ${escapeHtml(item2.size)}</div>
      ${photoAlignmentText(grp, item2) ? '<div>' + escapeHtml(photoAlignmentText(grp, item2)) + '</div>' : ''}
      <div style="font-size: 11px; color: var(--text-muted); word-break: break-all;"><strong>${escapeHtml(uiText("markup_587_4", "경로:"))}</strong> ${escapeHtml(item2.path)}</div>
    `;
  }

  // Check user explicit selection or default recommendation
  if (grp.user_keep_path) {
    if (grp.user_keep_path === item1.path) {
      if (cardLeft) cardLeft.classList.add('selected-keep');
      if (badgeLeft) badgeLeft.innerHTML = ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_588_1", "⭐ 사용자 선택 보존 원본")) + "</span>");
      if (badgeRight) badgeRight.innerHTML = ("<span class=\"badge badge-neutral\">" + escapeHtml(uiText("markup_589_1", "정리 대상 후보")) + "</span>");
    } else if (grp.user_keep_path === item2.path) {
      if (cardRight) cardRight.classList.add('selected-keep');
      if (badgeRight) badgeRight.innerHTML = ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_590_1", "⭐ 사용자 선택 보존 원본")) + "</span>");
      if (badgeLeft) badgeLeft.innerHTML = ("<span class=\"badge badge-neutral\">" + escapeHtml(uiText("markup_591_1", "정리 대상 후보")) + "</span>");
    }
  } else {
    if (item1.is_keep) {
      if (cardLeft) cardLeft.classList.add('selected-keep');
      if (badgeLeft) badgeLeft.innerHTML = ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_592_1", "⭐ 추천 보존 원본 (우수 해상도)")) + "</span>");
      if (badgeRight) badgeRight.innerHTML = ("<span class=\"badge badge-review\">" + escapeHtml(uiText("markup_593_1", "유사 사진 후보")) + "</span>");
    } else if (item2.is_keep) {
      if (cardRight) cardRight.classList.add('selected-keep');
      if (badgeRight) badgeRight.innerHTML = ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_594_1", "⭐ 추천 보존 원본 (우수 해상도)")) + "</span>");
      if (badgeLeft) badgeLeft.innerHTML = ("<span class=\"badge badge-review\">" + escapeHtml(uiText("markup_595_1", "유사 사진 후보")) + "</span>");
    }
  }

  // Update modal footer buttons for individual cleanup
  let keepItem = (grp.user_keep_path === item2.path || (!grp.user_keep_path && item2.is_keep)) ? item2 : item1;
  let candidateItem = (keepItem === item1) ? item2 : item1;

  const btnDryRun = document.getElementById('btn-photo-dry-run');
  const btnRecycle = document.getElementById('btn-photo-recycle');
  if (btnDryRun) {
    btnDryRun.disabled = !keepItem || !candidateItem;
  }
  if (btnRecycle) {
    const isProtected = candidateItem && (candidateItem.is_cloud_sync || candidateItem.is_protected);
    btnRecycle.disabled = !keepItem || !candidateItem || isProtected;
    if (isProtected) {
      const reason = (candidateItem && (candidateItem.protection_reason || candidateItem.cloud_protection_reason)) || uiText("web_detail_596", "시스템/클라우드 보호 항목");
      btnRecycle.title = uiText("web_251", "이 사진은 보호 대상({p1})이므로 휴지통으로 이동할 수 없습니다.", { p1: (reason) });
      btnRecycle.innerText = uiText("web_252", "🛡️ 삭제 불가 (보호된 사진)");
    } else if (candidateItem) {
      btnRecycle.title = uiText("web_253", "선택된 정리 대상 사본({p1})을 휴지통으로 안전하게 이동합니다.", { p1: (candidateItem.name) });
      btnRecycle.innerText = uiText("web_254", "🗑️ 선택한 사본 휴지통 이동");
    }
  }

  modal.style.display = 'flex';
}

function navPhotoCompareGroup(delta) {
  if (!similarPhotosData || !similarPhotosData.groups) return;
  const newIdx = currentCompareGroupIdx + delta;
  if (newIdx >= 0 && newIdx < similarPhotosData.groups.length) {
    currentCompareGroupIdx = newIdx;
    renderPhotoCompareModalGroup();
  }
}

function setPhotoKeepCandidate(side) {
  if (!similarPhotosData || !similarPhotosData.groups || currentCompareGroupIdx < 0) return;
  const grp = similarPhotosData.groups[currentCompareGroupIdx];
  if (!grp || !grp.items || grp.items.length < 2) return;

  const item1 = grp.items[0];
  const item2 = grp.items[1];

  if (side === 'left') {
    grp.user_keep_path = item1.path;
  } else {
    grp.user_keep_path = item2.path;
  }

  renderPhotoCompareModalGroup();
  updateMainPhotoBadges(grp);
}

function getCompareModalItems() {
  if (!similarPhotosData || !similarPhotosData.groups || currentCompareGroupIdx < 0) return null;
  const grp = similarPhotosData.groups[currentCompareGroupIdx];
  if (!grp || !grp.items || grp.items.length < 2) return null;
  const item1 = grp.items[0];
  const item2 = grp.items[1];
  let keepItem = (grp.user_keep_path === item2.path || (!grp.user_keep_path && item2.is_keep)) ? item2 : item1;
  let candidateItem = (keepItem === item1) ? item2 : item1;
  return { grp, keepItem, candidateItem };
}

function simulateSimilarPhotoDryRun() {
  const info = getCompareModalItems();
  if (!info) return alert(uiText("web_255", "대조할 유사 사진 정보가 없습니다."));
  const { keepItem, candidateItem } = info;

  pywebview.api.simulate_similar_photo_cleanup(candidateItem.path, keepItem.path).then((res) => {
    if (!res.safe) {
      return alert(uiText("web_256", "[사전 점검 차단]\n{p1}", { p1: (res.error) }));
    }
    let msg = uiText("web_detail_603", "[유사 사진 정리 사전 시뮬레이션 (Dry Run) 결과]\n\n");
    msg += uiText("web_detail_604", "• 정리 대상 사본: {p1} ({p2})\n", { p1: (res.target_name), p2: (res.target_size) });
    msg += uiText("web_detail_605", "• 보존 원본 사진: {p1}\n", { p1: (res.survivor_name) });
    msg += uiText("web_detail_606", "• 정리 대상 경로: {p1}\n\n", { p1: (res.target_path) });
    msg += uiText("web_detail_607", "✅ 최소 1개 원본 보존 불변성 및 안전 검증을 완벽하게 통과했습니다.\n휴지통 이동을 진행하시려면 [🗑️ 선택 사본 휴지통 이동]을 누르세요.");
    alert(msg);
  }).catch((err) => {
    alert(uiText("web_257", "시뮬레이션 중 오류 발생: {p1}", { p1: (err) }));
  });
}

function recycleSimilarPhotoAction() {
  if (recycleBusy) return;
  const info = getCompareModalItems();
  if (!info) return alert(uiText("web_258", "대조할 유사 사진 정보가 없습니다."));
  const { grp, keepItem, candidateItem } = info;

  if (candidateItem.is_protected || candidateItem.is_cloud_sync) {
    const reason = candidateItem.protection_reason || candidateItem.cloud_protection_reason || uiText("web_detail_610", "시스템/클라우드 보호 항목");
    return alert(uiText("web_259", "[휴지통 이동 불가]\n이 사진은 보호된 폴더에 위치하여 휴지통으로 이동할 수 없습니다.\n사유: {p1}", { p1: (reason) }));
  }

  let confirmMsg = uiText("web_260", "[유사 사진 휴지통 이동 승인]\n\n");
  confirmMsg += uiText('approval_photo_candidate', '• 삭제할 사진 사본: {name} ({size})\n  위치: {path}\n\n', {
    name: candidateItem.name, size: candidateItem.size, path: candidateItem.path,
  });
  confirmMsg += uiText('approval_photo_original', '• 영구 보존할 원본: {name} ({size})\n  위치: {path}\n\n', {
    name: keepItem.name, size: keepItem.size, path: keepItem.path,
  });
  confirmMsg += uiText('approval_photo_recycle', '위 사진 사본을 Windows 휴지통으로 안전하게 이동하시겠습니까?\n(* 실수로 삭제한 경우에도 Windows 휴지통에서 즉시 복원할 수 있습니다.)');

  if (!confirm(confirmMsg)) return;

  recycleBusy = true;
  pywebview.api.recycle_similar_photo(candidateItem.path, keepItem.path).then((res) => {
    showCleanupHistoryResult(res);
    if (!res.success) {
      return alert(uiText("web_261", "[이동 차단/실패]\n{p1}", { p1: (res.error) }));
    }
    alert(res.message);

    // Update in-memory data
    grp.items = grp.items.filter((it) => it.path !== candidateItem.path);
    if (grp.rotation_reference === candidateItem.path) grp.rotation_reference = '';
    if (grp.items.length < 2) {
      const groupIndex = similarPhotosData.groups.indexOf(grp);
      if (groupIndex >= 0) similarPhotosData.groups.splice(groupIndex, 1);
      if (similarPhotosData.groups.length === 0) {
        closePhotoCompareModal();
      } else {
        if (currentCompareGroupIdx >= similarPhotosData.groups.length) {
          currentCompareGroupIdx = similarPhotosData.groups.length - 1;
        }
        renderPhotoCompareModalGroup();
      }
    } else {
      renderPhotoCompareModalGroup();
    }
    renderSimilarPhotosTable();
  }).catch((err) => {
    alert(uiText("web_262", "휴지통 이동 중 오류 발생: {p1}", { p1: (err) }));
  }).finally(() => {
    recycleBusy = false;
  });
}

function closePhotoCompareModal() {
  const modal = document.getElementById('photo-compare-modal');
  if (modal) modal.style.display = 'none';
}

// -------------------------------------------------------------
// 7. View 6: 파일 편의 도구
// -------------------------------------------------------------
function switchToolsSubtab(subKey, btn) {
  document.querySelectorAll('#view-tools .segment-item').forEach((b) => b.classList.remove('active'));
  const targetBtn = btn || document.querySelector(`#view-tools .segment-item[onclick*="${subKey}"]`);
  if (targetBtn) targetBtn.classList.add('active');

  document.getElementById('tool-subtab-renamer').style.display = subKey === 'renamer' ? 'block' : 'none';
  document.getElementById('tool-subtab-converter').style.display = subKey === 'converter' ? 'block' : 'none';
  document.getElementById('tool-subtab-exif').style.display = subKey === 'exif' ? 'block' : 'none';
  document.getElementById('tool-subtab-encoding').style.display = subKey === 'encoding' ? 'block' : 'none';
  document.getElementById('tool-subtab-health').style.display = subKey === 'health' ? 'block' : 'none';
  document.getElementById('tool-subtab-backup').style.display = subKey === 'backup' ? 'block' : 'none';
}

let backupJobId = '';
let backupBusy = false;
const backupField = name => document.getElementById('backup-' + name);

function resetBackupPreview() {
  backupJobId = '';
  backupField('approve').disabled = true;
  for (const name of ['summary', 'excluded', 'status']) backupField(name).textContent = '';
}

function setBackupBusy(busy) {
  backupBusy = busy;
  const controls = document.querySelectorAll('#tool-subtab-backup input, #tool-subtab-backup textarea, #tool-subtab-backup button');
  for (const element of controls) element.disabled = busy;
  backupField('approve').disabled = true;
  backupField('cancel').disabled = !busy || !backupJobId;
  backupField('progress').hidden = !busy;
  backupField('progress').removeAttribute('value');
}

function showBackupError(code) {
  backupField('status').textContent = uiText('backup_error_' + code,
    uiText('backup_error_failed', '백업 작업을 완료할 수 없습니다.'));
}

async function chooseBackupFolder(name) {
  if (backupBusy) return;
  const wasReady = !backupField('approve').disabled;
  setBackupBusy(true);
  try {
    const title = uiText('backup_' + name, '폴더 선택');
    const folder = await pywebview.api.choose_folder(backupField(name).value, title);
    if (folder) {
      backupField(name).value = folder;
      resetBackupPreview();
    }
  } catch {
    showBackupError('destination');
  } finally {
    setBackupBusy(false);
    backupField('approve').disabled = !wasReady || !backupJobId;
  }
}

async function pollBackup() {
  let result;
  do {
    result = await pywebview.api.get_backup(backupJobId);
    if (!['previewing', 'running', 'cancelling'].includes(result.status)) break;
    const phase = result.status === 'cancelling' ? 'cancelling' : result.phase;
    backupField('status').textContent = uiText('backup_phase_' + phase, '백업 작업 중…');
    backupField('cancel').disabled = result.status === 'cancelling';
    const total = Number(result.plan?.total || 0);
    if (total && ['writing', 'verifying'].includes(phase)) {
      backupField('progress').value = Math.min(100, Number(result.bytes) * 100 / total);
    } else {
      backupField('progress').removeAttribute('value');
    }
    await new Promise(resolve => setTimeout(resolve, 180));
  } while (true);

  if (result.plan) {
    const plan = result.plan;
    backupField('summary').textContent = uiText('backup_summary', '', {
      source: plan.source, target: plan.target, files: plan.files.toLocaleString(),
      total: cleanupByteText(BigInt(plan.total)), free: cleanupByteText(BigInt(plan.free)), fs: plan.filesystem,
      required: cleanupByteText(BigInt(plan.required))
    });
    backupField('excluded').textContent = uiText('backup_excluded', '제외 목록') + '\n' +
      (plan.exclusions.join('\n') || uiText('backup_no_exclusions', '없음'));
  }
  if (result.error) showBackupError(result.error);
  else backupField('status').textContent = uiText('backup_status_' + result.status, '', {
    size: cleanupByteText(BigInt(result.zip_bytes))
  });
  return result.status === 'ready';
}

async function previewBackup() {
  if (backupBusy) return;
  resetBackupPreview();
  let ready = false;
  setBackupBusy(true);
  try {
    const exclusions = backupField('exclusions').value.split(/\r?\n/).filter(Boolean);
    const source = backupField('source').value.trim();
    const destination = backupField('destination').value.trim();
    if (!source || !destination) {
      showBackupError('folders');
      return;
    }
    const reply = await pywebview.api.start_backup_preview(source, destination, exclusions);
    if (reply.error) showBackupError(reply.error);
    else {
      backupJobId = reply.job_id;
      backupField('cancel').disabled = false;
      ready = await pollBackup();
    }
  } catch {
    showBackupError('failed');
  } finally {
    setBackupBusy(false);
    backupField('approve').disabled = !ready;
  }
}

async function approveBackup() {
  if (backupBusy || !backupJobId || backupField('approve').disabled) return;
  setBackupBusy(true);
  try {
    const reply = await pywebview.api.approve_backup(backupJobId);
    if (reply.error) showBackupError(reply.error);
    else await pollBackup();
  } catch {
    showBackupError('failed');
  } finally {
    setBackupBusy(false);
  }
}

async function cancelBackup() {
  if (backupBusy && backupJobId) {
    backupField('cancel').disabled = true;
    try {
      await pywebview.api.cancel_backup(backupJobId);
    } catch {
      showBackupError('failed');
    }
  }
}

const fileHealthPaths = [];
let fileHealthFolder = '';

function renderFileHealthControls() {
  const selected = fileHealthFolder ? [...fileHealthPaths, fileHealthFolder] : fileHealthPaths;
  document.getElementById('health-selection').hidden = !selected.length;
  document.getElementById('health-input-summary').textContent =
    uiText('health_selection', '선택 경로 {count}개', { count: selected.length });
  const list = document.getElementById('health-input-paths');
  list.replaceChildren(...selected.map(path => {
    const item = document.createElement('li');
    item.textContent = path;
    return item;
  }));
  for (const control of ['files', 'folder', 'clear', 'start']) {
    document.getElementById('health-' + control).disabled = pdfMergeBusy ||
      (['clear', 'start'].includes(control) && !selected.length);
  }
}

function resetFileHealthResults() {
  document.getElementById('health-results').hidden = true;
  document.getElementById('health-rows').replaceChildren();
  document.getElementById('health-summary').textContent = '';
  document.getElementById('health-action').textContent = '';
}

function clearFileHealth() {
  if (pdfMergeBusy) return;
  fileHealthPaths.length = 0;
  fileHealthFolder = '';
  resetFileHealthResults();
  renderFileHealthControls();
}

async function chooseFileHealth(folder) {
  if (pdfMergeBusy) return;
  pdfMergeBusy = true;
  renderPdfMergeInputs();
  showPdfJobControls('file-health-card');
  try {
    const result = await pywebview.api.choose_file_health_paths(folder);
    if (result.error) return pdfMergeError(result.error);
    if (result.folder) fileHealthFolder = result.folder;
    else if (result.paths?.length) fileHealthPaths.splice(0, fileHealthPaths.length, ...result.paths);
    else return;
    resetFileHealthResults();
    pdfMergeStatus('');
  } catch {
    pdfMergeError('io');
  } finally {
    pdfMergeBusy = false;
    renderPdfMergeInputs();
  }
}

function startFileHealth() {
  if (pdfMergeBusy || !(fileHealthPaths.length || fileHealthFolder)) return;
  resetFileHealthResults();
  return runPdfJob('file-health-card', fileHealthPaths.length,
    () => pywebview.api.start_file_health(fileHealthPaths, fileHealthFolder), 'health');
}

function showFileHealthResults(result, jobId) {
  const tbody = document.getElementById('health-rows');
  for (const [index, entry] of result.rows.entries()) {
    const row = tbody.insertRow();
    const path = row.insertCell();
    path.style.overflowWrap = 'anywhere';
    path.textContent = entry.path;
    row.insertCell().textContent = uiText('health_status_' + entry.status, entry.status);
    row.insertCell().textContent = uiText('health_reason_' + entry.reason, entry.reason);
    const action = row.insertCell();
    if (entry.status === 'access') continue;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-outline btn-sm';
    button.textContent = uiText('health_location', '위치 확인');
    button.addEventListener('click', async () => {
      const message = document.getElementById('health-action');
      try {
        const response = await pywebview.api.reveal_file_health_result(jobId, index);
        if (!response.success) throw new Error();
        message.textContent = uiText('web_070', '탐색기에 위치 확인을 요청했습니다.');
      } catch {
        message.textContent = uiText('health_reveal_error', '위치를 열 수 없습니다. 다시 검사해 주세요.');
      }
    });
    action.append(button);
  }
  document.getElementById('health-results').hidden = !result.rows.length;
  const kind = result.status === 'cancelled' ? 'cancelled' : result.partial ? 'partial' : 'done';
  document.getElementById('health-summary').textContent =
    uiText('health_' + kind, '', { count: result.rows.length });
}

// Tool 1: Batch Renamer
let renamePlan = [];
function loadRenameFilesAction() {
  previewRenameAction();
}

function previewRenameAction() {
  const folder = document.getElementById('rename-dir-input').value.trim();
  if (!folder) return alert(uiText("web_263", "폴더를 지정하세요."));

  const options = {
    find_str: document.getElementById('rename-find').value,
    replace_str: document.getElementById('rename-replace').value,
    prefix: document.getElementById('rename-prefix').value,
    suffix: document.getElementById('rename-suffix').value,
    add_numbering: document.getElementById('rename-num-chk').checked,
  };

  pywebview.api.preview_rename(folder, options).then((res) => {
    renamePlan = res.plan || [];
    const tbody = document.getElementById('rename-tbody');
    tbody.innerHTML = '';

    if (renamePlan.length === 0) {
      tbody.innerHTML = ("<tr><td colspan=\"3\" style=\"text-align: center; padding: 20px;\">" + escapeHtml(uiText("markup_619_1", "변경 대상 파일이 없습니다.")) + "</td></tr>");
      document.getElementById('btn-rename-exec').disabled = true;
      return;
    }

    let hasConflict = false;
    let changedCount = 0;
    renamePlan.forEach((it) => {
      const tr = document.createElement('tr');
      let statusBadge = ("<span class=\"badge badge-neutral\">" + escapeHtml(uiText("markup_620_1", "유지 (변경 없음)")) + "</span>");
      if (it.is_conflict) {
        hasConflict = true;
        const reason = it.conflict_reason || '충돌 발생';
        if (reason.includes('클라우드')) {
          statusBadge = `<span class="badge badge-warning" title="${escapeHtml(reason)}">${escapeHtml(uiText("markup_623_1", "🛡️ 클라우드 보호"))}</span>`;
        } else {
          statusBadge = `<span class="badge badge-danger" title="${escapeHtml(reason)}">${escapeHtml(uiText("markup_624_1", "⚠️ 충돌 ("))}${escapeHtml(reason)})</span>`;
        }
      } else if (it.is_changed) {
        changedCount++;
        statusBadge = ("<span class=\"badge badge-safe\">" + escapeHtml(uiText("markup_625_1", "변경 예정")) + "</span>");
      }

      tr.innerHTML = `
        <td>${escapeHtml(it.original_name)}</td>
        <td><strong>${escapeHtml(it.new_name)}</strong></td>
        <td>${statusBadge}</td>
      `;
      tbody.appendChild(tr);
    });

    const btnExec = document.getElementById('btn-rename-exec');
    btnExec.disabled = hasConflict || changedCount === 0;
    btnExec.innerText = changedCount > 0 ? uiText("web_264", "💾 변경 실행 ({p1}개)", { p1: (changedCount) }) : uiText("web_265", "💾 변경 실행");
  });
}

function executeRenameAction() {
  if (renamePlan.length === 0) return;
  if (!confirm(uiText("web_266", "미리보기와 같이 파일명을 변경하시겠습니까?"))) return;

  pywebview.api.execute_rename(renamePlan).then((res) => {
    alert(uiText("web_267", "파일명 일괄 변경 완료:\n• 성공: {p1}개\n• 실패: {p2}개", { p1: (res.success), p2: (res.failed) }));
    previewRenameAction();
  });
}

// Tool 2: Image Converter (Batch & Single)
let currentSingleImageMeta = null;

function switchConvMode(mode) {
  const btnBatch = document.getElementById('btn-conv-mode-batch');
  const btnSingle = document.getElementById('btn-conv-mode-single');
  const panelBatch = document.getElementById('conv-mode-batch-panel');
  const panelSingle = document.getElementById('conv-mode-single-panel');

  if (mode === 'batch') {
    if (btnBatch) btnBatch.classList.add('active');
    if (btnSingle) btnSingle.classList.remove('active');
    if (panelBatch) panelBatch.style.display = 'block';
    if (panelSingle) panelSingle.style.display = 'none';
  } else {
    if (btnBatch) btnBatch.classList.remove('active');
    if (btnSingle) btnSingle.classList.add('active');
    if (panelBatch) panelBatch.style.display = 'none';
    if (panelSingle) panelSingle.style.display = 'block';
  }
}

function browseSingleConvImage() {
  if (!ensureApiReady(uiText("web_268", "단일 이미지 선택"))) return;
  pywebview.api.choose_file([[uiText("web_detail_631", "이미지 파일"), '*.jpg;*.jpeg;*.png;*.webp;*.bmp']]).then((chosen) => {
    if (chosen) {
      document.getElementById('single-conv-file-input').value = chosen;
      loadSingleImageInfo(chosen);
    }
  });
}

function onSingleImageSelected() {
  const p = document.getElementById('single-conv-file-input').value.trim();
  if (p) {
    loadSingleImageInfo(p);
  }
}

function resetSingleConvResult() {
  const resBox = document.getElementById('single-conv-result-box');
  const resContent = document.getElementById('single-conv-result-content');
  if (resBox) resBox.style.display = 'none';
  if (resContent) resContent.innerHTML = '';
}

function onSingleOptionChanged() {
  resetSingleConvResult();
  updateSingleExpectedResolution();
}

function loadSingleImageInfo(filePath) {
  if (!filePath) return;
  resetSingleConvResult();
  pywebview.api.get_single_image_info(filePath).then((meta) => {
    const card = document.getElementById('single-conv-meta-card');
    if (!meta || !meta.success) {
      if (card) card.style.display = 'none';
      currentSingleImageMeta = null;
      updateSingleExpectedResolution();
      return;
    }
    currentSingleImageMeta = meta;
    if (card) card.style.display = 'block';
    document.getElementById('single-meta-res').innerText = meta.resolution || '-';
    document.getElementById('single-meta-size').innerText = meta.size_str || '-';
    document.getElementById('single-meta-fmt').innerText = meta.format || '-';

    const widthInput = document.getElementById('single-conv-width');
    const heightInput = document.getElementById('single-conv-height');
    if (widthInput && meta.width) {
      widthInput.value = meta.width;
    }
    if (heightInput && meta.height) {
      heightInput.value = meta.height;
    }
    updateSingleExpectedResolution();
  }).catch(() => {
    currentSingleImageMeta = null;
    updateSingleExpectedResolution();
  });
}

function onSingleResizeModeChange() {
  resetSingleConvResult();
  const mode = document.getElementById('single-conv-resize-mode').value;
  const widthBox = document.getElementById('single-conv-width-box');
  const heightBox = document.getElementById('single-conv-height-box');

  if (widthBox) {
    widthBox.style.display = mode === 'width_aspect' ? 'block' : 'none';
  }
  if (heightBox) {
    heightBox.style.display = mode === 'height_aspect' ? 'block' : 'none';
  }

  if (currentSingleImageMeta) {
    const widthInput = document.getElementById('single-conv-width');
    const heightInput = document.getElementById('single-conv-height');
    if (mode === 'width_aspect' && widthInput && (!widthInput.value || parseInt(widthInput.value, 10) <= 0)) {
      widthInput.value = currentSingleImageMeta.width || 800;
    }
    if (mode === 'height_aspect' && heightInput && (!heightInput.value || parseInt(heightInput.value, 10) <= 0)) {
      heightInput.value = currentSingleImageMeta.height || 800;
    }
  }

  updateSingleExpectedResolution();
}

function onSingleCustomDimensionInput() {
  resetSingleConvResult();
  updateSingleExpectedResolution();
}

function updateSingleExpectedResolution() {
  const box = document.getElementById('single-expected-res-box');
  const resLbl = document.getElementById('single-expected-res');
  const ratioLbl = document.getElementById('single-expected-ratio');
  const widthHint = document.getElementById('single-width-aspect-hint');
  const heightHint = document.getElementById('single-height-aspect-hint');

  if (!box || !resLbl) return;

  if (!currentSingleImageMeta || !currentSingleImageMeta.width || !currentSingleImageMeta.height) {
    box.style.display = 'none';
    return;
  }

  const origW = currentSingleImageMeta.width;
  const origH = currentSingleImageMeta.height;
  const mode = document.getElementById('single-conv-resize-mode').value;
  let expW = origW;
  let expH = origH;
  let desc = '';

  if (mode === 'none') {
    expW = origW;
    expH = origH;
    desc = uiText("web_detail_632", "(원본 크기 100% 유지)");
  } else if (mode === 'percent_80') {
    expW = Math.round(origW * 0.8);
    expH = Math.round(origH * 0.8);
    desc = uiText("web_detail_633", "(원본의 80% 축소)");
  } else if (mode === 'percent_50' || mode === 'percent') {
    expW = Math.round(origW * 0.5);
    expH = Math.round(origH * 0.5);
    desc = uiText("web_detail_634", "(원본의 50% 절반 축소)");
  } else if (mode === 'percent_30') {
    expW = Math.round(origW * 0.3);
    expH = Math.round(origH * 0.3);
    desc = uiText("web_detail_635", "(원본의 30% 축소)");
  } else if (mode === 'width_aspect') {
    const wVal = parseInt(document.getElementById('single-conv-width')?.value, 10);
    if (wVal > 0) {
      expW = wVal;
      expH = Math.round(origH * (wVal / origW));
      desc = uiText("web_detail_636", "(가로 {p1}px 기준 자동 비율 계산)", { p1: (wVal) });
      if (widthHint) widthHint.innerText = uiText("web_269", "원본 비율 유지: {p1} × {p2} px 로 변환됩니다.", { p1: (expW), p2: (expH) });
    } else {
      desc = uiText("web_detail_638", "(가로 너비를 입력하세요)");
    }
  } else if (mode === 'height_aspect') {
    const hVal = parseInt(document.getElementById('single-conv-height')?.value, 10);
    if (hVal > 0) {
      expH = hVal;
      expW = Math.round(origW * (hVal / origH));
      desc = uiText("web_detail_639", "(세로 {p1}px 기준 자동 비율 계산)", { p1: (hVal) });
      if (heightHint) heightHint.innerText = uiText("web_270", "원본 비율 유지: {p1} × {p2} px 로 변환됩니다.", { p1: (expW), p2: (expH) });
    } else {
      desc = uiText("web_detail_641", "(세로 높이를 입력하세요)");
    }
  }

  resLbl.innerText = `${expW} × ${expH} px`;
  if (ratioLbl) ratioLbl.innerText = desc;
  box.style.display = 'block';
}

function onSingleQualityChange(val) {
  resetSingleConvResult();
  const lbl = document.getElementById('single-quality-val');
  if (lbl) {
    lbl.innerText = `${val}% ${val >= 80 ? uiText("web_detail_642", "(권장 품질)") : uiText("web_detail_643", "(고압축)")}`;
  }
}

function executeSingleConvertAction() {
  if (!ensureApiReady(uiText("web_271", "단일 이미지 변환"))) return;
  const filePath = document.getElementById('single-conv-file-input').value.trim();
  if (!filePath) return alert(uiText("web_272", "변환할 이미지 파일을 선택하세요."));

  const targetFormat = document.getElementById('single-conv-fmt').value;
  const resizeMode = document.getElementById('single-conv-resize-mode').value;
  const quality = parseInt(document.getElementById('single-conv-quality').value, 10) || 85;
  const exactWidth = parseInt(document.getElementById('single-conv-width')?.value, 10) || 0;
  const exactHeight = parseInt(document.getElementById('single-conv-height')?.value, 10) || 0;

  let scalePercent = 100;
  if (resizeMode === 'percent_80') scalePercent = 80;
  else if (resizeMode === 'percent_50' || resizeMode === 'percent') scalePercent = 50;
  else if (resizeMode === 'percent_30') scalePercent = 30;

  const options = {
    target_format: targetFormat,
    resize_mode: resizeMode,
    scale_percent: scalePercent,
    exact_width: exactWidth,
    exact_height: exactHeight,
    quality: quality,
    suffix: '_converted',
  };

  const resBox = document.getElementById('single-conv-result-box');
  const resContent = document.getElementById('single-conv-result-content');
  if (resBox) resBox.style.display = 'block';
  if (resContent) resContent.innerHTML = uiText("web_detail_646", "단일 이미지 변환 처리 중...");

  pywebview.api.convert_single_image_api(filePath, options).then((res) => {
    if (!res.success) {
      if (resContent) {
        resContent.innerHTML = `<span style="color: var(--danger); font-weight: 600;">${escapeHtml(uiText("markup_647_1", "변환 실패:"))}</span> ${escapeHtml(res.message || uiText("web_detail_648", "알 수 없는 오류"))}`;
      }
      return;
    }

    if (resContent) {
      resContent.innerHTML = `
        <div><strong>${escapeHtml(uiText("markup_649_1", "• 변환 상태:"))}</strong> <span class="badge badge-safe">${escapeHtml(uiText("markup_649_2", "성공"))}</span> (${escapeHtml(res.message)})</div>
        <div><strong>${escapeHtml(uiText("markup_649_3", "• 원본 파일:"))}</strong> <code>${escapeHtml(filePath)}</code> (${escapeHtml(res.original_size)})</div>
        <div><strong>${escapeHtml(uiText("markup_649_4", "• 생성 파일:"))}</strong> <code>${escapeHtml(res.dest_path)}</code> (${escapeHtml(res.new_size)})</div>
        <div><strong>${escapeHtml(uiText("markup_649_5", "• 용량 절감:"))}</strong> <span style="color: var(--primary); font-weight: 700;">${res.saved_pct}${escapeHtml(uiText("markup_649_6", "% 절감"))}</span> ${escapeHtml(uiText("markup_649_7", "(원본 파일 100% 보존됨)"))}</div>
      `;
    }
    alert(uiText("web_273", "단일 이미지 변환이 완료되었습니다!\n\n생성 파일: {p1}\n용량: {p2} ➔ {p3}", { p1: (res.dest_path), p2: (res.original_size), p3: (res.new_size) }));
  }).catch((err) => {
    if (resContent) {
      resContent.innerHTML = `<span style="color: var(--danger);">${escapeHtml(uiText("markup_651_1", "오류 발생:"))}</span> ${escapeHtml(err)}`;
    }
  });
}

function executeConvertAction() {
  const folder = document.getElementById('conv-dir-input').value.trim();
  if (!folder) return alert(uiText("web_274", "이미지 폴더를 지정하세요."));

  const options = {
    target_format: document.getElementById('conv-fmt').value,
    resize_mode: document.getElementById('conv-resize-mode').value,
    scale_value: parseInt(document.getElementById('conv-scale-val').value, 10),
  };

  document.getElementById('conv-result-lbl').innerText = uiText("web_275", "이미지 일괄 변환 처리 중...");

  pywebview.api.convert_images(folder, options).then((res) => {
    document.getElementById('conv-result-lbl').innerText = uiText("web_276", "변환 완료: 성공 {p1}개 / 실패 {p2}개 (출력 폴더: converted_output)", { p1: (res.success), p2: (res.failed) });
    alert(uiText("web_277", "이미지 변환 완료!\n성공: {p1}개 파일이 'converted_output' 폴더에 안전하게 저장되었습니다.", { p1: (res.success) }));
  });
}

// Tool 3: EXIF Viewer
function readExifAction() {
  const file = document.getElementById('exif-file-input').value.trim();
  if (!file) return alert(uiText("web_278", "사진 파일을 선택하세요."));

  pywebview.api.get_image_exif(file).then((meta) => {
    const tbody = document.getElementById('exif-tbody');
    tbody.innerHTML = '';

    const isValValid = (v) => v && v !== '정보 없음' && v !== '-';
    const hasCameraExif = meta && (
      isValValid(meta.camera_make) ||
      isValValid(meta.camera_model) ||
      isValValid(meta.date_taken) ||
      isValValid(meta.exposure_time) ||
      isValValid(meta.f_number) ||
      isValValid(meta.iso) ||
      isValValid(meta.focal_length) ||
      Boolean(meta.has_gps)
    );

    if (!meta || !hasCameraExif) {
      const basicRows = meta ? [
        [uiText("web_detail_658", "파일명"), meta.filename],
        [uiText("web_detail_659", "파일 크기"), meta.size],
        [uiText("web_detail_660", "해상도"), meta.resolution],
        [uiText("web_detail_661", "이미지 포맷"), meta.format],
      ] : [];

      let html = '';
      basicRows.forEach(([prop, val]) => {
        html += `<tr><td><strong>${escapeHtml(prop)}</strong></td><td>${escapeHtml(val)}</td></tr>`;
      });
      html += `<tr><td colspan="2" style="text-align: center; padding: 26px; color: var(--text-muted); line-height: 1.6; background: var(--surface-inset);">${escapeHtml(uiText("markup_662_1", "📷 촬영 정보(EXIF)가 없는 이미지입니다."))}<br><span style="font-size: 11px;">${escapeHtml(uiText("markup_662_2", "(카메라로 직접 촬영된 원본 사진에서 카메라 모델, 촬영 일시, 조리개값 등의 EXIF 정보를 확인할 수 있습니다)"))}</span></td></tr>`;
      tbody.innerHTML = html;
      return;
    }

    const rows = [
      [uiText("web_detail_663", "파일명"), meta.filename],
      [uiText("web_detail_664", "파일 크기"), meta.size],
      [uiText("web_detail_665", "해상도"), meta.resolution],
      [uiText("web_detail_666", "이미지 포맷"), meta.format],
      [uiText("web_detail_667", "카메라 제조사"), meta.camera_make || uiText("web_detail_668", "정보 없음")],
      [uiText("web_detail_669", "카메라 모델"), meta.camera_model || uiText("web_detail_670", "정보 없음")],
      [uiText("web_detail_671", "촬영 일시"), meta.date_taken || uiText("web_detail_672", "정보 없음")],
      [uiText("web_detail_673", "노출 시간"), meta.exposure_time || uiText("web_detail_674", "정보 없음")],
      [uiText("web_detail_675", "조리개 값"), meta.f_number || uiText("web_detail_676", "정보 없음")],
      [uiText("web_detail_677", "ISO 감도"), meta.iso || uiText("web_detail_678", "정보 없음")],
      [uiText("web_detail_679", "초점 거리"), meta.focal_length || uiText("web_detail_680", "정보 없음")],
      [uiText("web_detail_681", "GPS 위치 정보"), meta.has_gps ? uiText("web_detail_682", "포함됨") : uiText("web_detail_683", "없음")],
    ];

    rows.forEach(([prop, val]) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `<td><strong>${escapeHtml(prop)}</strong></td><td>${escapeHtml(val)}</td>`;
      tbody.appendChild(tr);
    });
  });
}

// -------------------------------------------------------------
// 8. View 7: 백업·폴더 대조 비교
// -------------------------------------------------------------
let diffResults = null;
let diffCurrentFilter = 'ALL';
let diffBusy = false;
const diffCountFields = {
  IDENTICAL: 'identical', SAMPLE_MATCH: 'sample_match', SIZE_MATCH: 'size_match',
  MODIFIED: 'modified', MISSING: 'missing', NEW_IN_TARGET: 'new_in_target', UNVERIFIED: 'unverified',
};

function setDiffStatusFilter(status) {
  diffCurrentFilter = status;
  const filters = ['ALL', ...Object.keys(diffCountFields)];
  filters.forEach((f) => {
    const btn = document.getElementById(`diff-flt-btn-${f}`);
    if (btn) {
      if (f === status) {
        btn.className = 'btn btn-xs btn-primary diff-flt-btn';
      } else {
        btn.className = 'btn btn-xs btn-outline diff-flt-btn';
      }
    }
  });
  renderDiffTable();
}

function renderDiffTable() {
  const tbody = document.getElementById('diff-tbody');
  if (!tbody) return;
  if (!diffResults) {
    tbody.innerHTML = ("<tr><td colspan=\"6\" style=\"text-align: center; color: var(--text-muted); padding: 30px;\">" + escapeHtml(uiText("markup_684_1", "폴더를 선택하고 [백업·폴더 대조 분석]을 누르세요.")) + "</td></tr>");
    return;
  }
  const entries = diffResults.entries || [];
  const filtered = diffCurrentFilter === 'ALL'
    ? entries
    : entries.filter((e) => e.status === diffCurrentFilter);

  tbody.innerHTML = '';
  if (filtered.length === 0) {
    const filterNames = {
      'ALL': uiText("web_detail_685", "비교할 파일이 없습니다."),
      'IDENTICAL': uiText("web_detail_686", "일치하는 파일이 없습니다."),
      'MODIFIED': uiText("web_detail_687", "변경된 파일이 없습니다."),
      'MISSING': uiText("web_detail_688", "대상 경로에 누락된 파일이 없습니다."),
      'NEW_IN_TARGET': uiText("web_detail_689", "대상 경로에 신규 추가된 파일이 없습니다."),
    };
    const emptyMsg = filterNames[diffCurrentFilter] || uiText("web_detail_690", "해당 상태의 파일이 없습니다.");
    tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; color: var(--text-muted); padding: 30px;">${escapeHtml(emptyMsg)}</td></tr>`;
    return;
  }

  filtered.forEach((e) => {
    const tr = document.createElement('tr');
    const badgeClass = e.status === 'IDENTICAL' ? 'badge-safe' : ['MODIFIED', 'UNVERIFIED'].includes(e.status)
      ? 'badge-review' : e.status === 'MISSING' ? 'badge-danger' : 'badge-primary';
    const sourceRel = escapeHtml(e.source_rel_path || e.rel_path);
    const targetRel = escapeHtml(e.target_rel_path || e.rel_path);

    let actionHtml = '';
    if (['IDENTICAL', 'SAMPLE_MATCH', 'SIZE_MATCH'].includes(e.status)) {
      actionHtml = `
        <button class="btn btn-xs btn-outline" data-rel="${targetRel}" onclick="openDiffItem(this.dataset.rel, 'target')" title="${escapeHtml(uiText("markup_695_1", "파일 열기"))}">${escapeHtml(uiText("markup_695_2", "열기"))}</button>
        <button class="btn btn-xs btn-outline" data-rel="${targetRel}" onclick="revealDiffLocation(this.dataset.rel, 'target')" title="${escapeHtml(uiText("markup_695_3", "탐색기에서 위치 열기"))}">${escapeHtml(uiText("markup_695_4", "📁 위치"))}</button>
      `;
    } else if (e.status === 'MODIFIED') {
      actionHtml = `
        <button class="btn btn-xs btn-outline" data-rel="${sourceRel}" onclick="openDiffItem(this.dataset.rel, 'source')" title="${escapeHtml(uiText("markup_696_1", "기준 파일 열기"))}">${escapeHtml(uiText("markup_696_2", "기준"))}</button>
        <button class="btn btn-xs btn-outline" data-rel="${targetRel}" onclick="openDiffItem(this.dataset.rel, 'target')" title="${escapeHtml(uiText("markup_696_3", "대상 파일 열기"))}">${escapeHtml(uiText("markup_696_4", "대상"))}</button>
        <button class="btn btn-xs btn-outline" data-rel="${targetRel}" onclick="revealDiffLocation(this.dataset.rel, 'target')" title="${escapeHtml(uiText("markup_696_5", "탐색기에서 대상 위치 열기"))}">📁</button>
      `;
    } else if (e.status === 'MISSING') {
      actionHtml = `
        <button class="btn btn-xs btn-outline" data-rel="${escapeHtml(e.rel_path)}" onclick="openDiffItem(this.dataset.rel, 'source')" title="${escapeHtml(uiText("markup_697_1", "기준 원본 파일 열기"))}">${escapeHtml(uiText("markup_697_2", "기준 원본"))}</button>
        <button class="btn btn-xs btn-outline" data-rel="${escapeHtml(e.rel_path)}" onclick="revealDiffLocation(this.dataset.rel, 'source')" title="${escapeHtml(uiText("markup_697_3", "탐색기에서 기준 위치 열기"))}">📁</button>
      `;
    } else if (e.status === 'NEW_IN_TARGET') {
      actionHtml = `
        <button class="btn btn-xs btn-outline" data-rel="${escapeHtml(e.rel_path)}" onclick="openDiffItem(this.dataset.rel, 'target')" title="${escapeHtml(uiText("markup_698_1", "대상 최신 파일 열기"))}">${escapeHtml(uiText("markup_698_2", "대상 최신"))}</button>
        <button class="btn btn-xs btn-outline" data-rel="${escapeHtml(e.rel_path)}" onclick="revealDiffLocation(this.dataset.rel, 'target')" title="${escapeHtml(uiText("markup_698_3", "탐색기에서 대상 위치 열기"))}">📁</button>
      `;
    }

    tr.innerHTML = `
      <td style="text-align: center;"><span class="badge ${badgeClass}">${escapeHtml(e.status_label)}</span></td>
      <td title="${escapeHtml(e.rel_path)}"><strong>${escapeHtml(e.rel_path)}</strong></td>
      <td style="text-align: right;">${escapeHtml(e.source_size)}</td>
      <td style="text-align: right;">${escapeHtml(e.target_size)}</td>
      <td>${escapeHtml(e.detail)}</td>
      <td style="text-align: center; white-space: nowrap;">${actionHtml}</td>
    `;
    tbody.appendChild(tr);
  });
}

function installFolderSnapshot() {
  const view = document.getElementById('view-diff');
  if (!view || document.getElementById('folder-snapshot') || !pywebview.api.get_folder_snapshot) return;
  const panel = document.createElement('details');
  panel.id = 'folder-snapshot';
  panel.className = 'help-section-card';
  panel.innerHTML = `
    <summary><!--ui:panel_42-->정리 전후 폴더 구조 비교</summary>
    <p><!--ui:panel_43-->기준 기록은 화면을 새로고침해도 유지됩니다. 앱을 종료하면 사라집니다. 복사·정리 작업이 끝난 뒤 동일한 폴더와 조건으로 비교하세요.</p>
    <fieldset id="folder-snapshot-options" class="help-section-card">
      <legend><!--ui:panel_44-->새 기준 기록 조건</legend>
      <div class="control-bar" style="flex-wrap: wrap;">
        <input data-ui-aria-label="panel_38" data-ui-placeholder="panel_38" id="folder-snapshot-root" class="input-text" aria-label="기준 폴더 전체 경로" placeholder="기준 폴더 전체 경로" required>
        <button id="folder-snapshot-browse" type="button" class="btn btn-outline"><!--ui:panel_45-->폴더 선택…</button>
        <input data-ui-aria-label="panel_39" data-ui-placeholder="panel_40" id="folder-snapshot-extensions" class="input-text" aria-label="비교할 확장자" placeholder="확장자 (예: pdf, jpg)">
        <label><input id="folder-snapshot-recursive" type="checkbox" checked><!--ui:panel_46--> 하위 폴더 포함</label>
      </div>
    </fieldset>
    <div class="control-bar" style="flex-wrap: wrap;">
      <button id="folder-snapshot-record" type="button" class="btn btn-primary"><!--ui:panel_47-->새 기준 기록</button>
      <button id="folder-snapshot-compare" type="button" class="btn btn-success" disabled><!--ui:panel_48-->현재 상태 비교</button>
      <button id="folder-snapshot-cancel" type="button" class="btn btn-outline" disabled><!--ui:panel_34-->작업 취소</button>
    </div>
    <p id="folder-snapshot-baseline"></p>
    <p id="folder-snapshot-status" role="status"></p>
    <div class="progress-track" hidden><div class="progress-bar" id="folder-snapshot-progress"></div></div>
    <p id="folder-snapshot-result"></p>
    <ul id="folder-snapshot-errors" hidden></ul>
    <div id="folder-snapshot-pages" hidden>
      <button id="folder-snapshot-prev" type="button" class="btn btn-outline btn-sm"><!--ui:panel_06-->이전 페이지</button>
      <button id="folder-snapshot-next" type="button" class="btn btn-outline btn-sm"><!--ui:panel_07-->다음 페이지</button>
      <span id="folder-snapshot-page"></span>
    </div>
    <div style="overflow-x: auto;" hidden>
      <table data-ui-aria-label="panel_41" class="data-table" aria-label="정리 전후 폴더 구조 비교 결과">
        <thead><tr><th><!--ui:panel_49-->상대 경로</th><th><!--ui:panel_50-->상태</th><th><!--ui:panel_51-->기준 종류·크기·수정일</th><th><!--ui:panel_52-->현재 종류·크기·수정일</th><th><!--ui:panel_53-->이동 근거</th></tr></thead>
        <tbody id="folder-snapshot-rows"></tbody>
      </table>
    </div>`;
  view.querySelector('.card').after(panel);

  const find = key => panel.querySelector('#folder-snapshot-' + key);
  const root = find('root');
  const extensions = find('extensions');
  const recursive = find('recursive');
  const status = find('status');
  const bar = find('progress');
  const rowList = find('rows');
  const errors = find('errors');
  const number = value => BigInt(value).toLocaleString('ko-KR');
  const sizes = values => uiText('snapshot_sizes', '파일 {files}개 · 폴더 {folders}개 · {bytes} B', {
    files: number(values.files), folders: number(values.folders), bytes: number(values.bytes),
  });
  const eventCount = (label, count) => uiText('count_events', '{label} {count}건', { label: uiLabel(label), count: number(count) });
  const labels = { added: '추가', removed: '제거', modified: '변경', kept: '유지 (메타데이터)', unknown: '미확인' };
  let last = null;
  let busy = false;
  let starting = false;
  let request = 0;

  function buttons(active) {
    busy = active;
    find('options').disabled = active;
    find('record').disabled = active;
    find('compare').disabled = active || !last?.can_compare;
    find('cancel').disabled = !active || !last?.job_id || last.status === 'cancelling';
    bar.parentElement.hidden = !active;
  }

  function render(state) {
    last = state;
    const active = ['recording', 'comparing', 'cancelling'].includes(state.status);
    const baseline = state.baseline;
    if (baseline && !root.value) {
      root.value = baseline.root;
      extensions.value = baseline.extensions.join(', ');
      recursive.checked = baseline.recursive;
    }
    find('baseline').textContent = baseline ? [
      `${uiLabel('기준')} ${baseline.root}`, baseline.recorded, uiLabel(baseline.recursive ? '하위 폴더 포함' : '바로 아래 항목만'),
      baseline.extensions.join(', ') || uiLabel('모든 확장자'), sizes(baseline.totals), eventCount('보호 제외', baseline.protected_count),
    ].join(' · ') : '';
    buttons(active);
    const states = {
      idle: '저장된 기준 기록이 없습니다.', recording: '기준 폴더 기록 중…', recorded: '기준 기록 완료',
      comparing: state.phase === 'compare' ? '기준과 현재 구조 비교 중…' : '현재 폴더 탐색 중…',
      completed: '비교 완료', partial: '부분 비교', failed: '폴더 작업 실패',
      cancelled: '작업 취소 · 현재 상태 미확인', cancelling: '취소 처리 중…', invalidated: '기준 기록 무효',
    };
    const text = [
      uiLabel(states[state.status]), uiLabel(state.reason), state.error_count && eventCount('접근·탐색 오류', state.error_count),
      active && state.root, active && uiText('count_labeled', '{label} {count}개', { label: uiLabel('확인'), count: number(state.processed) }), active && state.path,
    ].filter(Boolean).join(' · ');
    if (status.textContent !== text) status.textContent = text;
    if (active) setScanMeter(bar, 'indeterminate');

    const signed = value => (BigInt(value) > 0n ? '+' : '') + number(value);
    const delta = state.delta;
    find('result').textContent = state.after ? [
      `${uiLabel(state.status === 'partial' ? '현재 확인됨' : '현재')} ${sizes(state.after)}`,
      delta ? uiText('snapshot_delta', '증감 파일 {files}개 · 폴더 {folders}개 · {bytes} B', {
        files: signed(delta.files), folders: signed(delta.folders), bytes: signed(delta.bytes),
      }) : uiLabel('전체 증감 미확인'),
      ...Object.entries(state.counts).map(([key, count]) => eventCount(labels[key], count)),
      eventCount('이력 확인 이동', state.moves.confirmed), eventCount('추정 이동', state.moves.inferred),
      eventCount('보호 제외', state.protected_count), state.history_note,
      uiLabel('유지는 메타데이터 비교 결과이며 본문 동일성은 미확인입니다.'),
    ].filter(Boolean).join(' · ') : '';
    errors.replaceChildren();
    for (const [path, detail] of state.errors) {
      const item = document.createElement('li');
      item.textContent = `${path || '기준 폴더'} · ${detail}`;
      errors.append(item);
    }
    errors.hidden = !state.errors.length;

    const formatEntry = item => {
      if (!item) return '—';
      return [item.kind === 'folder' ? uiLabel('폴더') : `${uiLabel('파일')} · ${number(item.size_bytes)} B`, item.modified].join(' · ');
    };
    rowList.replaceChildren();
    for (const item of state.rows) {
      const move = item.move;
      const evidence = move ? `${uiLabel(move.kind === 'confirmed' ? '작업 이력 확인' : '메타데이터 추정')} · ${move.other}` : '—';
      const row = rowList.insertRow();
      for (const value of [item.path, uiLabel(labels[item.state]), formatEntry(item.before), formatEntry(item.after), evidence]) {
        const cell = row.insertCell();
        cell.textContent = value;
        cell.style.overflowWrap = 'anywhere';
      }
    }
    rowList.closest('table').parentElement.hidden = !state.rows.length;
    find('pages').hidden = state.pages <= 1;
    find('page').textContent = `${state.page + 1} / ${state.pages}`;
    find('prev').disabled = state.page === 0;
    find('next').disabled = state.page + 1 >= state.pages;
    find('prev').onclick = () => load(state.page - 1);
    find('next').onclick = () => load(state.page + 1);
    return active;
  }

  async function load(page = 0) {
    if (starting) return;
    const token = ++request;
    try {
      const result = await pywebview.api.get_folder_snapshot(page);
      if (token !== request) return;
      if (result.error) throw new Error(result.error);
      if (render(result)) setTimeout(() => { if (request === token) load(page); }, 200);
    } catch (error) {
      if (token !== request) return;
      last = null;
      buttons(false);
      status.textContent = uiText("web_279", "폴더 작업 조회 실패 · {p1}", { p1: (error.message || error) });
    }
  }

  async function start(method, ...args) {
    if (busy || !ensureApiReady(uiText("web_280", "정리 전후 폴더 구조 비교"))) return;
    request++;
    starting = true;
    buttons(true);
    find('cancel').disabled = true;
    setScanMeter(bar, 'indeterminate');
    status.textContent = uiText("web_281", "폴더 작업 시작 중…");
    try {
      const result = await pywebview.api[method](...args);
      starting = false;
      await load();
      if (result.error && last?.status !== 'invalidated') status.textContent = result.error;
    } catch (error) {
      starting = false;
      buttons(false);
      status.textContent = uiText("web_282", "폴더 작업 시작 실패 · {p1}", { p1: (error.message || error) });
    }
  }

  find('browse').onclick = async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const chosen = await pywebview.api.choose_folder(root.value);
      if (chosen && !busy) root.value = chosen;
    } catch (error) {
      status.textContent = uiText("web_283", "폴더 선택 실패 · {p1}", { p1: (error.message || error) });
    } finally {
      button.disabled = false;
    }
  };
  find('record').onclick = () => {
    if (root.reportValidity()) start('start_folder_snapshot', root.value.trim(), {
      extensions: extensions.value.trim(), recursive: recursive.checked,
    });
  };
  find('compare').onclick = () => start('compare_folder_snapshot');
  find('cancel').onclick = async () => {
    const button = find('cancel');
    button.disabled = true;
    try {
      const result = await pywebview.api.cancel_folder_snapshot(last?.job_id);
      if (result.error && busy) throw new Error(result.error);
    } catch (error) {
      if (!busy) return;
      button.disabled = false;
      status.textContent = uiText("web_284", "취소 요청 실패 · {p1}", { p1: (error.message || error) });
    }
  };
  panel.addEventListener('snapshotrefresh', () => load());
  panel.addEventListener('toggle', () => { if (panel.open) load(); });
  load();
}

async function runDiffAction() {
  if (diffBusy) return;
  const src = document.getElementById('diff-src-input').value.trim();
  const tgt = document.getElementById('diff-tgt-input').value.trim();
  if (!src || !tgt) return alert(uiText("web_285", "기준 경로와 비교 대상 경로를 모두 지정하세요."));

  const summaryLbl = document.getElementById('diff-summary-lbl');
  const start = document.getElementById('diff-start');
  const cancel = document.getElementById('diff-cancel');
  diffBusy = start.disabled = true;
  cancel.hidden = cancel.disabled = false;
  diffResults = null;
  const setBadge = (id, count) => {
    const el = document.getElementById(id);
    if (el) el.innerText = count || 0;
  };
  for (const status of ['ALL', ...Object.keys(diffCountFields)]) setBadge('diff-cnt-' + status, 0);
  if (summaryLbl) summaryLbl.innerText = uiText("web_286", "대조 분석 중...");

  const tbody = document.getElementById('diff-tbody');
  tbody.innerHTML = `
    <tr>
      <td colspan="6" style="text-align: center; padding: 35px;">
        <div class="progress-bar-indeterminate" style="margin: 0 auto 12px; max-width: 320px;"></div>
        <div style="font-size: 13px; color: var(--navy); font-weight: 600;"><span class="ui-spinner"></span> ${escapeHtml(uiText('compare_reading', '두 경로의 파일 목록과 대조 기준을 확인 중입니다...'))}</div>
        <div style="font-size: 11px; color: var(--text-muted); margin-top: 4px;">${escapeHtml(uiText('compare_wait', '백업 파일 및 대용량 폴더 분석 시 수 초 정도 소요될 수 있습니다.'))}</div>
      </td>
    </tr>
  `;

  try {
    const res = await pywebview.api.compare_folders(src, tgt, document.getElementById('diff-mode').value);
    if (res.error) throw new Error(res.error);
    diffResults = res;
    if (summaryLbl) {
      summaryLbl.innerText = res.cancelled
        ? uiText('diff_cancelled', '비교가 취소되었습니다. 처리한 행만 표시합니다.')
        : uiText('diff_complete', '결과 {count}개 · 판정 불가 {unknown}개',
          { count: res.entries.length, unknown: res.unverified });
    }
    setBadge('diff-cnt-ALL', res.entries.length);
    for (const [status, field] of Object.entries(diffCountFields)) setBadge('diff-cnt-' + status, res[field]);
    setDiffStatusFilter(diffCurrentFilter || 'ALL');
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; color: var(--danger-color); padding: 30px;">${escapeHtml(uiText('compare_failure_detail', '대조 비교 실패: {detail}', { detail: String(err) }))}</td></tr>`;
    if (summaryLbl) summaryLbl.innerText = uiText("web_288", "대조 비교 실패");
  } finally {
    diffBusy = start.disabled = false;
    cancel.hidden = true;
  }
}

async function cancelDiffAction() {
  if (!diffBusy) return;
  const button = document.getElementById('diff-cancel');
  button.disabled = true;
  document.getElementById('diff-summary-lbl').innerText = uiText('pdf_cancelling', '취소 대기 중입니다.');
  try {
    if (!(await pywebview.api.cancel_folder_diff()).cancelled) button.disabled = false;
  } catch {
    button.disabled = false;
  }
}

function openDiffItem(relPath, targetType) {
  if (!relPath) return;
  if (!ensureApiReady(uiText("web_289", "대조 파일 열기"))) return;
  pywebview.api.open_diff_file(relPath, targetType).then((res) => {
    if (res.blocked) {
      if (confirm(uiText("web_290", "[보안 정책 실행 차단]\n{p1}\n\n파일 위치를 탐색기에서 확인하시겠습니까?", { p1: (res.error) }))) {
        revealDiffLocation(relPath, targetType);
      }
    } else if (!res.success) {
      alert(uiText("web_291", "파일 열기 실패: {p1}", { p1: (res.error) }));
    }
  }).catch((err) => {
    alert(uiText("web_292", "파일 열기 처리 오류: {p1}", { p1: (err) }));
  });
}

function revealDiffLocation(relPath, targetType) {
  if (!relPath) return;
  if (!ensureApiReady(uiText("web_293", "대조 위치 열기"))) return;
  pywebview.api.reveal_diff_location(relPath, targetType).then((res) => {
    if (!res.success) {
      alert(uiText("web_294", "위치 열기 실패: {p1}", { p1: (res.error) }));
    }
  }).catch((err) => {
    alert(uiText("web_295", "위치 열기 처리 오류: {p1}", { p1: (err) }));
  });
}

function exportDiffCsv() {
  if (!diffResults) return alert(uiText("web_296", "내보낼 대조 결과가 없습니다."));
  pywebview.api.export_diff_csv(diffResults).then((res) => {
    if (res.saved) alert(uiText("web_297", "CSV 파일이 성공적으로 저장되었습니다:\n{p1}", { p1: (res.path) }));
    else if (res.error) alert(uiText('diff_export_failed', '저장하지 못했습니다. 기존 파일과 저장 위치를 확인하세요.'));
  });
}

function exportDiffJson() {
  if (!diffResults) return alert(uiText("web_298", "내보낼 대조 결과가 없습니다."));
  pywebview.api.export_diff_json(diffResults).then((res) => {
    if (res.saved) alert(uiText("web_299", "JSON 파일이 성공적으로 저장되었습니다:\n{p1}", { p1: (res.path) }));
    else if (res.error) alert(uiText('diff_export_failed', '저장하지 못했습니다. 기존 파일과 저장 위치를 확인하세요.'));
  });
}

function openExternalUrl(url) {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.open_external_url) {
    window.pywebview.api.open_external_url(url);
  } else {
    window.open(url, '_blank');
  }
}

// -------------------------------------------------------------
// 9. Contextual Help & User Manual System (8 Menus x 6 Items)
// -------------------------------------------------------------
const MENU_HELP_DATA = {
  dashboard: {
    title: '통합 대시보드',
    purpose: '시스템 전체의 안전 정리 가능 용량, 검토 필요 항목, 대용량 파일 현황을 한눈에 요약 확인하고 원클릭으로 해당 정리 화면으로 즉시 연결합니다.',
    stepsHtml: `
      <ol style="margin: 0; padding-left: 20px;">
        <li>프로그램 실행 후 상단 요약 카드에서 안전 정리 용량과 검토 대상 파일 수를 확인합니다.</li>
        <li>자세한 확인이나 정리를 원하는 요약 카드(안전 정리, 검토 필요 항목, 대용량 TOP20, 보호된 시스템/코드)를 마우스로 클릭합니다.</li>
        <li>자동으로 '디스크·파일 정리' 메뉴로 이동하며 해당 필터 또는 모드가 즉시 적용되어 상세 항목을 확인할 수 있습니다.</li>
      </ol>
    `,
    example: "바탕화면이나 다운로드에 임시파일이 많을 때 '안전 정리 가능: 1.2 GB' 카드를 클릭하면 즉시 디스크 정리 화면의 [안전 정리] 목록으로 전환됩니다.",
    verification: '상단 4대 카드의 용량(B, KB, MB, GB 단위) 및 파일 개수를 확인하고 카드를 클릭했을 때 해당 필터가 적용된 정리 화면으로 부드럽게 이동하는지 확인합니다.',
    cautions: '대시보드 카드는 안전한 요약 조회 및 필터 연결 도구입니다. 카드를 클릭하더라도 파일이 자동 삭제되거나 임의로 수정되지 않으므로 안심하고 누르셔도 됩니다.',
    buttonDisableReason: '대시보드는 실시간 상태 조회 전용 패널이므로 비활성화되는 작업 버튼이 없습니다. 백엔드 연결 전에는 안전하게 0 B로 표시됩니다.',
  },
  cleaner: {
    title: '디스크·파일 정리 (안전 정밀 분석)',
    purpose: '임시파일(.tmp), 캐시, 오래된 로그 파일, 불필요한 0바이트 파일 등 디스크 용량을 낭비하는 항목을 안전성 3등급(안전 정리, 검토 대상, 보호 파일)으로 정밀 분류하여 안전하게 정리합니다.',
    stepsHtml: `
      <ol style="margin: 0; padding-left: 20px;">
        <li>[찾아보기] 버튼을 눌러 검사할 드라이브(예: C:\\) 또는 특정 작업 폴더를 선택합니다.</li>
        <li>[🔍 파일 검사 시작] 버튼을 누르고 진행률 막대와 실시간 탐색 경로를 확인합니다.</li>
        <li>검사 완료 후 표에서 '안전 정리(초록)' 항목을 확인하고 필요 시 '검토 대상(주황)' 항목을 수동 선택합니다.</li>
        <li>보호할 경로는 [사용자 지정 보호 폴더]에 등록합니다. 유형·확장자 통계와 트리맵은 확인된 분석 용량을 표시하고, 정리 작업 이력은 승인 후 실제 처리 결과를 표시합니다.</li>
        <li>[통합 파일 검색]에서 이름, 확장자, 크기, 날짜 조건을 조합하고 경로를 복사하거나 결과를 TXT·CSV로 저장할 수 있습니다.</li>
        <li>같은 탭의 [파일 버전 계보 분석]은 기준 이름과 확장자를 기준으로 묶고, 용량이 같은 후보의 SHA-256을 비교합니다. 최신 파일의 원본 여부는 미확정입니다.</li>
        <li>[관련 문서 자동 그룹 추천]은 업무 문서 파일명이 직접 공유하는 핵심 식별어로 그룹을 제안합니다. 후보가 10,000개를 넘으면 폴더 범위를 줄이세요.</li>
        <li>빈 폴더는 경로를 미리 본 뒤 필요한 항목만 선택해 휴지통으로 이동합니다. [임시·잔여 후보] 필터는 기존 안전 등급을 유지합니다.</li>
        <li>서브탭에서 '0바이트 파일'을 선택하여 불필요한 빈 파일을 확인하고 안전 정리할 수 있습니다. (시스템/패키지 필수 0바이트 파일은 자동으로 🛡️ 보호 처리됩니다.)</li>
        <li>[🔍 정리 시뮬레이션] 버튼을 눌러 실제 삭제 전 휴지통 이동 안전성을 사전 점검(Dry Run)합니다.</li>
        <li>안전성이 확인되면 [🗑️ 선택 항목 휴지통 이동] 버튼을 눌러 안전하게 휴지통으로 정리합니다.</li>
      </ol>
    `,
    example: "작업 폴더의 임시(.tmp) 파일을 검사하고 시뮬레이션을 확인한 뒤 휴지통으로 이동합니다.",
    verification: "목록의 '안전 정리', '검토 대상', '보호 파일' 배지와 권장 조치 사유를 확인하고, 휴지통 이동 후 성공/차단/실패 건수가 담긴 결과 팝업을 확인합니다.",
    cautions: '시스템·클라우드·등록한 보호 경로는 보호 정책이 적용됩니다. 파일 버전 계보와 문서 추천은 읽기 전용입니다. 문서 추천은 일반어·날짜를 제외한 이름 식별어를 쓰며, 본문이나 업무 관계는 확인할 수 없습니다.',
    buttonDisableReason: '검사 진행 중에는 중복 실행 방지를 위해 [검사 시작]이 비활성화되고 [취소]만 활성화됩니다. 또한 체크된 파일이 0개일 때는 오작동 방지를 위해 [휴지통 이동]과 [정리 시뮬레이션]이 비활성화됩니다.',
  },
  downloads: {
    title: '스마트 파일 정리',
    purpose: '선택한 폴더의 파일을 확장자별로 분류합니다. 사용자 규칙이 있으면 지정한 목적지가 우선합니다.',
    stepsHtml: `
      <ol style="margin: 0; padding-left: 20px;">
        <li>정리할 폴더와 분류 방식을 선택한 뒤 [폴더 분석]을 누릅니다. 하위 폴더까지 분석하려면 [하위 폴더 포함]을 선택하세요.</li>
        <li>파일 모으기는 원본 폴더와 확장자, 목적지를 지정하세요. 기본은 복사입니다. 상대 폴더 구조는 각 원본 폴더를 기준으로 유지합니다.</li>
        <li>외장 장치로 복사할 때는 [여러 폴더 파일 모으기] → [USB·외장하드 안전 복사]에서 기존 대상 폴더를 선택합니다. [안전 복사 사전 점검]으로 볼륨·공간·경로·충돌을 확인한 뒤 승인하세요.</li>
        <li>사진 날짜 분류는 EXIF 촬영일을 기준으로 이미지 아래 날짜 폴더를 만듭니다. 촬영일을 확인할 수 없으면 미확인으로 분류합니다. 필요하면 파일 수정일(Windows 현지 날짜)을 대신 사용하도록 선택하세요. 이 모드에서는 사용자 규칙의 경로 대신 날짜별 경로를 사용합니다.</li>
        <li>폴더 선택에서는 빠른 접근·즐겨찾기·최근 폴더를 사용할 수 있습니다. 이동을 되돌리려면 [정리 작업 이력]에서 해당 작업의 복원을 미리 보세요.</li>
        <li>카테고리 필터(문서/이미지 등)를 활용하거나 전체 목록에서 정리할 파일을 체크(또는 [전체 선택])합니다.</li>
        <li>[1단계: 선택한 파일(N개) 이동 계획 미리보기] 버튼을 눌러 이동 계획 모달을 엽니다. (미리보기 단계에서는 실제 파일이 이동되지 않으며, 취소 시 아무런 파일 변경이 없습니다.)</li>
        <li>각 파일의 분류 대상 경로와 이름 충돌 방지 번호 부여 여부를 꼼꼼히 확인합니다.</li>
        <li>하단의 [✅ 2단계: 최종 승인 및 파일 이동 실행] 버튼을 눌러 안전하게 이동을 완료합니다.</li>
      </ol>
    `,
    example: '문서 세부 분류를 선택하면 보고서 PDF는 문서\\PDF, 스프레드시트는 문서\\엑셀에 정리합니다.',
    verification: '1단계 미리보기 모달에서 대상 경로를 사전 확인하고, 2단계 실행 후 이동 성공 건수 안내 및 실제 폴더 내 서브폴더 생성 결과를 확인합니다.',
    cautions: '하위 폴더 분석에서는 등록한 분류 목적지를 제외합니다. 다른 볼륨이거나 동일 볼륨을 확인할 수 없는 이동·되돌리기는 차단됩니다. USB·외장하드 안전 복사는 FAT32의 4 GiB 이상 파일과 덮어쓰기를 차단합니다. SHA-256 검증 범위는 본문이며 원본과 미완료 .jy_collecting을 보존합니다.',
    buttonDisableReason: '체크박스로 선택된 파일이 0개일 때는 사용자의 의도치 않은 전체 이동을 방지하기 위해 [이동 계획 미리보기] 버튼이 비활성화되며 "파일을 먼저 선택하세요" 안내가 표시됩니다.',
  },
  duplicates: {
    title: '완전 중복 파일 정밀 탐색 (SHA-256)',
    purpose: '파일명이나 수정일시가 달라도 파일 내용(암호화 해시 SHA-256)이 1바이트 오차 없이 100% 동일한 완전 중복 사본을 찾아내어 낭비되는 용량을 회수합니다.',
    stepsHtml: `
      <ol style="margin: 0; padding-left: 20px;">
        <li>검사 대상 폴더를 선택하고 필터(모든 파일/사진만/동영상만)를 설정합니다.</li>
        <li>[👥 중복 파일 탐색 (SHA-256)]을 눌러 파일 크기 분류 -> 부분 해시 -> 전체 SHA-256 정밀 분석을 거칩니다. (검사 진행 중 중단하려면 [취소] 버튼을 누릅니다.)</li>
        <li>검사 완료 후 기본 선택은 0개이며, [사본만 자동 선택]을 누르면 추천 원본 1개를 남기고 나머지 사본만 안전하게 체크됩니다.</li>
        <li>[🔍 정리 시뮬레이션]으로 최소 1개 원본 보존 여부를 사전 검증한 후 [🗑️ 선택 사본 휴지통 이동]을 누릅니다.</li>
        <li>선택된 체크박스를 모두 초기화하려면 [선택 해제] 버튼을 누릅니다. (검사 진행 중 취소와 검사 완료 후 선택 해제는 별도로 작동합니다.)</li>
      </ol>
    `,
    example: '외장하드 백업본과 내 PC에 중복 저장된 동일한 대용량 동영상 2개 중 1개 사본만 안전하게 휴지통으로 이동합니다.',
    verification: "결과 표에서 각 그룹별로 동일 해시를 가진 파일들이 묶여 표시되며, '추천 원본(보존)' 녹색 배지와 '중복 사본(정리 대상)' 주황 배지를 통해 구분할 수 있습니다.",
    cautions: '각 중복 그룹당 최소 1개의 원본 파일은 시스템이 강제로 보존하므로 전체 삭제가 불가능합니다. 또한 OneDrive 클라우드 동기화 파일은 체크박스가 비활성화되어 클라우드 데이터가 보호됩니다.',
    buttonDisableReason: '탐색된 중복 파일이 모두 클라우드(OneDrive) 또는 시스템 보호 대상인 경우(정리 가능 사본 0개) [사본만 자동 선택]이 비활성화되고 보호 안내 배너가 표시됩니다. 또한 선택된 사본이 0개일 때는 [휴지통 이동], [정리 시뮬레이션], [선택 해제]가 비활성화됩니다.',
  },
  photos: {
    title: '유사 사진 탐색',
    purpose: '연속 촬영(연사), 이미지 리사이즈, 압축률 변경, 미세한 밝기/색감 차이가 있는 유사한 사진들을 Pillow dHash 지각 해시로 탐색하여 최고 화질 원본 보존을 지원합니다. (바이트 단위 완전 일치를 찾는 중복 탐색과 달리 시각적 유사도를 판정합니다.)',
    stepsHtml: `
      <ol style="margin: 0; padding-left: 20px;">
        <li>사진 폴더를 지정하고 유사도 기준(권장: 92% 이상 유사, 매우 엄격: 95% 이상, 완화: 88% 이상)을 선택합니다.</li>
        <li>[🖼️ 유사 사진 탐색] 버튼을 눌러 사진 dHash 분석 및 그룹 클러스터링을 진행합니다.</li>
        <li>검출된 유사 사진 그룹에서 [대조] 버튼을 클릭합니다.</li>
        <li>스크롤 위치 변경 없이 열리는 1:1 대조 모달에서 두 사진의 썸네일, 해상도, 파일 크기를 면밀히 비교합니다.</li>
        <li>[⭐ 이 사진을 보존 원본으로 선택]을 클릭하여 사용자가 원하는 원본을 지정합니다. (이전/다음 그룹으로 이동하더라도 사용자 선택 상태가 보존됩니다.)</li>
        <li>모달을 닫고 목록으로 복귀해도 기존 스크롤 위치가 그대로 유지됩니다.</li>
      </ol>
    `,
    example: '스마트폰 카메라로 연속 촬영한 3장의 비슷한 인물 사진 중 눈을 깜빡이지 않고 해상도가 가장 높은 원본 1장을 대조하여 선별 보존합니다.',
    verification: "대조 버튼 클릭 시 모달 창 내에서 좌우 사진의 해상도와 파일 크기, 그리고 알고리즘 기반 '추천 보존 원본'과 사용자가 직접 고른 '사용자 선택 보존 원본' 배지를 명확히 구분하여 확인할 수 있습니다.",
    cautions: '유사 사진은 직접 대조한 뒤 정리 대상을 선택합니다. 유사 동영상 탐색은 지원하지 않습니다. 동영상은 용량 통계, 다운로드 분류, 완전 중복 파일 탐색에 포함됩니다.',
    buttonDisableReason: '사진 분석 작업 중에는 [유사 사진 탐색] 버튼이 비활성화되며 안전한 중단을 위해 [취소] 버튼만 활성화됩니다.',
  },
  tools: {
    title: '파일 편의 도구',
    purpose: '파일명 변경, 이미지 편집·변환, EXIF 확인, 텍스트 인코딩 변환, 손상 파일 탐색, 프로젝트 수동 백업을 제공합니다.',
    stepsHtml: `
      <ol style="margin: 0; padding-left: 20px;">
        <li>상단에서 원하는 도구를 선택합니다. 사진 편집 기능은 이미지 크기·형식 변환 탭에 있습니다.</li>
        <li><strong>파일명 일괄 변경:</strong> 폴더 선택 후 변경 규칙을 설정하고 [미리보기 갱신]으로 확인 후 실행합니다. (규칙이 없거나 변경 없는 파일은 충돌로 오인되지 않고 안전하게 '유지'됩니다.)</li>
        <li><strong>이미지 크기·형식 변환:</strong> [단일 이미지 변환] 또는 [폴더 일괄 변환] 모드를 선택하여 WebP, JPEG, PNG 형식 변환 및 비율/너비 축소를 수행합니다. 원본은 100% 보존되며 새 파일로 생성됩니다.</li>
        <li><strong>사진 EXIF 정보 확인:</strong> 개별 사진 파일을 선택하면 즉시 카메라 제조사, 촬영 일시, 조리개, ISO 등이 표에 출력되며, EXIF가 없는 이미지는 친절한 안내 메시지가 표시됩니다.</li>
        <li>텍스트 인코딩 변환은 원문을 미리 본 뒤 사본을 저장합니다. 손상 파일 탐색은 지원 형식의 상태를 확인합니다. 프로젝트 수동 백업은 제외 목록과 여유 공간을 점검한 뒤 ZIP으로 저장합니다.</li>
      </ol>
    `,
    example: '대용량 PNG를 축소한 WebP 사본으로 저장하거나 여행 사진 파일명에 순차 번호를 붙입니다.',
    verification: "파일명 일괄 변경은 표에서 '변경 예정', '유지', '충돌 발생' 배지를 통해 사전 확인이 가능하며, 단일 이미지 변환 시 생성된 파일 경로와 전후 용량 절감률이 즉시 표시됩니다.",
    cautions: '이름 변경 전 미리보기를 확인하세요. 변환과 백업은 새 파일로 저장하며 지원 형식과 충돌 안내는 각 도구에서 확인할 수 있습니다.',
    buttonDisableReason: '파일명 변경 옵션에서 변경될 내용이 없거나(0개) 기존 파일과의 이름 충돌이 감지되면 파일 유실 방지를 위해 [변경 실행] 버튼이 자동으로 비활성화됩니다.',
  },
  diff: {
    title: '백업·폴더 대조 비교',
    purpose: '두 폴더 또는 ZIP 백업과 폴더를 대조할 수 있습니다. 정리 전후 폴더 구조 비교는 같은 폴더를 기준 기록과 대조해 변경과 용량 증감을 보여줍니다.',
    stepsHtml: `
      <ol style="margin: 0; padding-left: 20px;">
        <li>[기준 폴더(Source)]에 원본 백업 폴더 경로를 지정하거나, [ZIP 파일 선택] 버튼으로 백업 ZIP 압축파일을 직접 지정합니다.</li>
        <li>[비교 대상 폴더(Target)]에 현재 작업 대상 폴더 경로를 지정합니다.</li>
        <li>[📊 대조 비교 시작] 버튼을 누르고 트리 순회 및 크기·일시 비교를 진행합니다.</li>
        <li>결과 표에서 🟢 일치, 🟡 변경됨, 🔴 대상 누락, 🔵 대상 신규 상태를 확인합니다.</li>
        <li>필요 시 [CSV로 내보내기] 또는 [JSON으로 내보내기] 버튼을 눌러 대조 보고서를 파일로 저장합니다.</li>
        <li>[정리 전후 폴더 구조 비교]에서는 정리 전에 폴더와 필터를 정해 [새 기준 기록]을 누릅니다. 정리 후 [현재 상태 비교]에서 증감과 이력 확인 이동·추정 이동을 확인하세요.</li>
      </ol>
    `,
    example: '외장하드에 보관된 백업 ZIP 압축파일과 현재 PC의 작업 폴더를 압축 해제 없이 직접 대조하여 수정되거나 누락된 파일 목록을 즉시 파악합니다.',
    verification: '상단 요약 라벨(일치 N개 | 변경 N개 | 누락 N개 | 신규 N개)과 결과 테이블의 컬러 배지를 통해 두 폴더의 동기화 상태를 한눈에 확인할 수 있습니다.',
    cautions: '빠른 비교는 큰 파일의 앞·뒤 표본과 ZIP의 경로·크기를 확인합니다. 전체 내용 일치는 전체를 읽은 항목에만 표시합니다. 전후 구조 비교의 유지는 메타데이터 판정입니다. 보호 정책이 바뀌면 새 기준을 기록하세요. 기준은 앱을 종료하면 사라집니다.',
    buttonDisableReason: '기준 폴더 또는 대상 폴더 경로가 입력되지 않았거나, 대조 결과가 아직 생성되지 않은 상태에서는 [내보내기] 버튼이 비활성화됩니다.',
  },
  pdf: {
    title: 'PDF·문서 도구',
    purpose: 'PDF 합치기·나누기, 페이지 편집, 사진과 PDF 간 변환, 무손실 용량 줄이기, 텍스트 추출, 비밀번호 설정·제거를 제공합니다.',
    stepsHtml: '<ol><li>작업 카드를 고르고 입력 파일과 필요한 페이지 또는 순서를 지정합니다.</li><li>화면에 표시된 지원 범위와 결과를 확인한 뒤 작업을 실행합니다.</li></ol>',
    example: '여러 JPG·PNG 사진을 순서대로 배치하고 한 장당 한 쪽인 PDF를 저장합니다.',
    verification: '저장한 사본 경로 또는 추출한 텍스트를 결과 영역에서 확인합니다.',
    cautions: '일반 도구는 비암호화 일반 PDF를 지원합니다. 양식·서명·첨부·활성 콘텐츠와 링크·주석의 처리 범위는 카드별 안내를 확인하세요. 텍스트 추출은 OCR을 제공하지 않습니다. 암호 제거에는 유효한 권한과 암호가 필요합니다.',
    buttonDisableReason: '지원되는 입력, 올바른 페이지 범위, 저장 위치 등 작업에 필요한 정보를 지정해야 합니다.',
  },
  about: {
    title: '사용 설명서 & 프로그램 정보',
    purpose: '9개 메뉴의 사용법과 안전 정책, 버전 및 라이선스를 확인합니다.',
    stepsHtml: `
      <ol style="margin: 0; padding-left: 20px;">
        <li>좌측 사이드바에서 [사용 설명서 & 프로그램 정보] 메뉴를 클릭합니다.</li>
        <li>상세 매뉴얼을 스크롤하여 각 기능별 사용법과 안전 정책을 확인합니다.</li>
        <li>화면 상단 헤더의 [❓ 도움말] 버튼을 누르면 언제든지 현재 보고 있는 메뉴의 맞춤 도움말이 팝업으로 즉시 제공됩니다.</li>
      </ol>
    `,
    example: '안전 정리와 검토 대상의 구체적 차이나 OneDrive 클라우드 보호 정책의 작동 원리를 확인하고자 할 때 열람합니다.',
    verification: '프로그램 버전(v2.6.0), 외부 런타임 설치 안내 및 배포본의 라이선스 고지 위치를 확인할 수 있습니다.',
    cautions: 'Windows x64 배포본 실행에는 Microsoft Visual C++ v14 Redistributable(x64)이 필요합니다. 기본 화면은 WebView2 Evergreen을 사용하며, Tkinter 화면은 별도 기능 구성을 제공합니다.',
    buttonDisableReason: '정보 열람 전용 안내 화면이므로 비활성화되는 작업 버튼이 없습니다.',
  },
};

function openCurrentMenuHelp() {
  openMenuHelp(currentActiveNavId || 'dashboard');
}

function openMenuHelp(menuId) {
  const id = Object.hasOwn(MENU_HELP_DATA, menuId) ? menuId : 'about';
  const original = MENU_HELP_DATA[id];
  const helpText = field => uiText('help_' + id + '_' + field, original[field]);
  const steps = uiText('help_' + id + '_stepsHtml', '');
  const stepsHtml = steps
    ? '<ol>' + steps.split('\n').map(step => '<li>' + escapeHtml(step) + '</li>').join('') + '</ol>'
    : original.stepsHtml;
  const modal = document.getElementById('help-modal');
  const title = document.getElementById('help-modal-title');
  const body = document.getElementById('help-modal-body');
  if (!modal || !title || !body) return;

  title.innerText = uiText('web_316', '📖 {p1} 사용 안내', { p1: helpText('title') });
  body.innerHTML = `
    <div style="display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 14px; padding-bottom: 10px; border-bottom: 1px solid var(--border);">
      <button class="btn btn-outline btn-sm ${menuId === 'dashboard' ? 'btn-primary' : ''}" onclick="openMenuHelp('dashboard')">${escapeHtml(uiText('nav_dashboard', '대시보드'))}</button>
      <button class="btn btn-outline btn-sm ${menuId === 'cleaner' ? 'btn-primary' : ''}" onclick="openMenuHelp('cleaner')">${escapeHtml(uiText('nav_cleaner', '디스크 정리'))}</button>
      <button class="btn btn-outline btn-sm ${menuId === 'downloads' ? 'btn-primary' : ''}" onclick="openMenuHelp('downloads')">${escapeHtml(uiText('nav_downloads', '스마트 파일 정리'))}</button>
      <button class="btn btn-outline btn-sm ${menuId === 'duplicates' ? 'btn-primary' : ''}" onclick="openMenuHelp('duplicates')">${escapeHtml(uiText('nav_duplicates', '중복 파일'))}</button>
      <button class="btn btn-outline btn-sm ${menuId === 'photos' ? 'btn-primary' : ''}" onclick="openMenuHelp('photos')">${escapeHtml(uiText('nav_photos', '유사 사진'))}</button>
      <button class="btn btn-outline btn-sm ${menuId === 'tools' ? 'btn-primary' : ''}" onclick="openMenuHelp('tools')">${escapeHtml(uiText('nav_tools', '편의 도구'))}</button>
      <button class="btn btn-outline btn-sm ${menuId === 'diff' ? 'btn-primary' : ''}" onclick="openMenuHelp('diff')">${escapeHtml(uiText('nav_diff', '폴더 대조'))}</button>
      <button class="btn btn-outline btn-sm ${menuId === 'pdf' ? 'btn-primary' : ''}" onclick="openMenuHelp('pdf')">${escapeHtml(uiText('nav_pdf', 'PDF·문서 도구'))}</button>
      <button class="btn btn-outline btn-sm ${menuId === 'about' ? 'btn-primary' : ''}" onclick="openMenuHelp('about')">${escapeHtml(uiText('nav_about', '프로그램 정보'))}</button>
    </div>
    <div class="help-section-card">
      <div class="help-section-title">1. ${escapeHtml(uiText('html_423', '기능 목적'))}</div>
      <div class="help-section-body">${escapeHtml(helpText('purpose'))}</div>
    </div>
    <div class="help-section-card">
      <div class="help-section-title">2. ${escapeHtml(uiText('html_425', '사용 순서'))}</div>
      <div class="help-section-body">${stepsHtml}</div>
    </div>
    <div class="help-section-card">
      <div class="help-section-title">3. ${escapeHtml(uiText('help_example', '실제 사용 예시'))}</div>
      <div class="help-section-body">${escapeHtml(helpText('example'))}</div>
    </div>
    <div class="help-section-card">
      <div class="help-section-title">4. ${escapeHtml(uiText('help_verification', '결과 확인 방법'))}</div>
      <div class="help-section-body">${escapeHtml(helpText('verification'))}</div>
    </div>
    <div class="help-section-card" style="border-left-color: var(--danger-color);">
      <div class="help-section-title" style="color: var(--danger-color);">5. ${escapeHtml(uiText('help_safety', '주의할 사항 및 안전 정책'))}</div>
      <div class="help-section-body">${escapeHtml(helpText('cautions'))}</div>
    </div>
    <div class="help-section-card" style="border-left-color: var(--text-dim);">
      <div class="help-section-title" style="color: var(--text-dim);">6. ${escapeHtml(uiText('help_disabled', '버튼 비활성화 이유 안내'))}</div>
      <div class="help-section-body">${escapeHtml(helpText('buttonDisableReason'))}</div>
    </div>
  `;
  modal.style.display = 'flex';
}

function closeHelpModal() {
  const modal = document.getElementById('help-modal');
  if (modal) modal.style.display = 'none';
}
