/*
 * This file is part of NeuraSelf-UwU.
 * Copyright (c) 2025-Present Routo
 *
 * NeuraSelf-UwU is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 */

function _deepEqual(a, b) {
    if (a === b) return true;
    if (a === null || b === null || a === undefined || b === undefined) return a === b;
    if (typeof a !== typeof b) return false;
    if (Array.isArray(a) || Array.isArray(b)) {
        if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
        return a.every((v, i) => _deepEqual(v, b[i]));
    }
    if (typeof a === 'object') {
        const ka = Object.keys(a);
        const kb = Object.keys(b);
        if (ka.length !== kb.length) return false;
        return ka.every(k => Object.prototype.hasOwnProperty.call(b, k) && _deepEqual(a[k], b[k]));
    }
    return false;
}

function isFieldOverridden(path) {
    if (configMode !== 'per_account' || !globalConfigSnapshot || !path) return false;
    const parts = path.split('.');
    const curVal = getDeep(currentConfig, parts);
    const globVal = getDeep(globalConfigSnapshot, parts);
    if (globVal === undefined) return false;
    return !_deepEqual(curVal, globVal);
}

function categoryHasOverride(cat) {
    if (configMode !== 'per_account' || !globalConfigSnapshot || !cat) return false;
    if (cat.id === 'cat-response_handling') {
        return TOP_LEVEL_RESPONSE_KEYS.some(k => isFieldOverridden(k));
    }
    const curObj = getDeep(currentConfig, cat.path.split('.'));
    const globObj = getDeep(globalConfigSnapshot, cat.path.split('.'));
    return !_deepEqual(curObj, globObj);
}

async function fetchSettingsMeta() {
    try {
        const res = await fetch('/api/settings/meta');
        if (!res.ok) return null;
        const meta = await res.json();
        globalConfigSnapshot = meta.global_config || null;
        configOverridesMap = meta.overrides || {};
        configMetaAccounts = Array.isArray(meta.accounts) ? meta.accounts : [];
        return meta;
    } catch (_e) {
        return null;
    }
}

window.loadConfig = async function () {
    const meta = await fetchSettingsMeta();

    if (configMode === 'per_account') {
        if (!configAccountId || !configMetaAccounts.find(a => a.id === configAccountId)) {
            if (currentAccountId && configMetaAccounts.find(a => a.id === currentAccountId)) {
                configAccountId = currentAccountId;
            } else if (configMetaAccounts.length > 0) {
                configAccountId = configMetaAccounts[0].id;
            } else {
                configAccountId = currentAccountId || null;
            }
        }
    }

    const q = (configMode === 'per_account' && configAccountId)
        ? `?id=${encodeURIComponent(configAccountId)}`
        : '';

    try {
        const r = await fetch(`/api/settings${q}`);
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        currentConfig = await r.json();
        originalConfig = JSON.parse(JSON.stringify(currentConfig));
        renderSettingsModeUI(meta);
        renderSettings(currentConfig);
        checkDirty();
    } catch (_e) {
        showToast('Failed to load configuration', 'error');
    }
};

window.setConfigMode = async function (nextMode) {
    if (nextMode === configMode) return;
    const isDirty = originalConfig !== null && JSON.stringify(currentConfig) !== JSON.stringify(originalConfig);
    if (isDirty && !confirm('You have unsaved changes. Discard them and switch configuration mode?')) {
        return;
    }
    configMode = nextMode === 'per_account' ? 'per_account' : 'global';
    await loadConfig();
};

window.onConfigAccountChange = async function (nextAccountId) {
    if (!nextAccountId || nextAccountId === configAccountId) return;
    const isDirty = originalConfig !== null && JSON.stringify(currentConfig) !== JSON.stringify(originalConfig);
    if (isDirty && !confirm('You have unsaved changes. Discard them and switch account?')) {
        const sel = document.getElementById('config-account-select');
        if (sel) sel.value = configAccountId;
        return;
    }
    configAccountId = nextAccountId;
    await loadConfig();
};

window.resetAccountToGlobal = async function (btn) {
    if (configMode !== 'per_account' || !configAccountId) return;
    const acc = configMetaAccounts.find(a => a.id === configAccountId);
    const label = acc ? acc.username : configAccountId;
    if (!confirm(`Reset "${label}" to Global Settings? All custom overrides for this account will be deleted.`)) {
        return;
    }
    await withButtonLock(btn, async () => {
        try {
            const res = await fetch(`/api/settings/${encodeURIComponent(configAccountId)}`, {
                method: 'DELETE'
            });
            const data = await res.json();
            if (!res.ok || data.status !== 'success') {
                showToast(data.message || 'Failed to reset account overrides', 'error');
                return;
            }
            showToast(`"${label}" reverted to Global Settings`, 'success');
            await loadConfig();
        } catch (_e) {
            showToast('Request failed while resetting account', 'error');
        }
    }, 'Resetting...');
};

function renderSettingsModeUI(meta) {
    const btnGlobal = document.getElementById('mode-btn-global');
    const btnAccount = document.getElementById('mode-btn-per-account');
    const notice = document.getElementById('settings-mode-notice');
    const acctControls = document.getElementById('cfg-account-controls');
    const acctSelect = document.getElementById('config-account-select');
    const acctPills = document.getElementById('cfg-account-pills');
    const acctBadge = document.getElementById('cfg-account-status-badge');
    const resetBtn = document.getElementById('btn-reset-account-global');

    if (btnGlobal) {
        btnGlobal.classList.toggle('active', configMode === 'global');
        btnGlobal.setAttribute('aria-selected', String(configMode === 'global'));
    }
    if (btnAccount) {
        btnAccount.classList.toggle('active', configMode === 'per_account');
        btnAccount.setAttribute('aria-selected', String(configMode === 'per_account'));
    }

    const total = meta ? meta.total_accounts : configMetaAccounts.length;
    const inheriting = meta ? meta.inheriting_count : 0;
    const customCount = meta ? meta.custom_count : 0;

    if (notice) {
        if (configMode === 'global') {
            notice.className = 'settings-mode-notice global-mode';
            if (total > 0) {
                notice.textContent = `Global defaults (config/global_settings.json): ${inheriting} of ${total} account(s) inherit these settings directly (${customCount} with custom overrides).`;
            } else {
                notice.textContent = 'Global defaults (config/global_settings.json): applies to all accounts unless overridden per account.';
            }
        } else {
            notice.className = 'settings-mode-notice account-mode';
            const ov = configAccountId ? configOverridesMap[configAccountId] : null;
            if (configAccountId && ov && ov.has_override) {
                notice.textContent = `Custom Override active (${configAccountId}_settings.json): ${ov.override_keys_count} overridden key(s) highlighted below. Other fields inherit from global_settings.json.`;
            } else if (configAccountId) {
                notice.textContent = `Inheriting Global: Account ${configAccountId} currently has no custom override file. Editing any field creates a sparse override.`;
            } else {
                notice.textContent = 'No connected or overridden accounts found yet. Connect an account or switch to Global Settings.';
            }
        }
    }

    if (acctControls) {
        acctControls.hidden = configMode !== 'per_account';
    }

    if (configMode === 'per_account') {
        if (acctSelect) {
            if (!configMetaAccounts.length) {
                acctSelect.innerHTML = '<option value="">No accounts available</option>';
                acctSelect.disabled = true;
            } else {
                acctSelect.disabled = false;
                acctSelect.innerHTML = configMetaAccounts.map(acc => {
                    const ov = configOverridesMap[acc.id];
                    const suffix = ov && ov.has_override ? `Custom Override (${ov.override_keys_count})` : 'Global';
                    return `<option value="${escapeAttr(acc.id)}" ${acc.id === configAccountId ? 'selected' : ''}>${escapeHtml(acc.username)} [${suffix}]</option>`;
                }).join('');
            }
        }

        if (acctPills) {
            acctPills.innerHTML = configMetaAccounts.map(acc => {
                const ov = configOverridesMap[acc.id];
                const isCustom = Boolean(ov && ov.has_override);
                const badgeCls = isCustom ? 'custom' : 'global';
                const badgeTxt = isCustom ? `Custom (${ov.override_keys_count})` : 'Global';
                return `
                    <button type="button" class="cfg-acct-pill ${acc.id === configAccountId ? 'active' : ''}"
                        onclick="onConfigAccountChange('${escapeAttr(acc.id)}')">
                        <span>${escapeHtml(acc.username)}</span>
                        <span class="scope-badge ${badgeCls}">${badgeTxt}</span>
                    </button>
                `;
            }).join('');
        }

        const currentOv = configAccountId ? configOverridesMap[configAccountId] : null;
        const hasOv = Boolean(currentOv && currentOv.has_override);
        if (acctBadge) {
            acctBadge.className = `scope-badge ${hasOv ? 'custom' : 'global'}`;
            acctBadge.textContent = hasOv ? `Custom Override (${currentOv.override_keys_count})` : 'Global';
        }
        if (resetBtn) {
            resetBtn.disabled = !configAccountId || !hasOv;
            resetBtn.title = hasOv ? 'Delete per-account override file and inherit global_settings.json' : 'Account already uses Global Settings';
        }
    }
}

function buildConfigCategories(cfg) {
    const cats = [];
    const keys = Object.keys(cfg || {});

    const presentResponseKeys = TOP_LEVEL_RESPONSE_KEYS.filter(k => k in cfg);
    if (presentResponseKeys.length > 0) {
        const responseObj = {};
        presentResponseKeys.forEach(k => { responseObj[k] = cfg[k]; });
        cats.push({
            id: 'cat-response_handling',
            name: CONFIG_CATEGORY_LABELS.response_handling,
            hint: CONFIG_CATEGORY_HINTS.response_handling,
            path: '',
            isResponseGroup: true,
            data: responseObj
        });
    }

    const orderedKeys = [
        ...CONFIG_SECTION_ORDER.filter(k => keys.includes(k)),
        ...keys.filter(k => !CONFIG_SECTION_ORDER.includes(k) && !TOP_LEVEL_RESPONSE_KEYS.includes(k))
    ];

    orderedKeys.forEach(key => {
        if (key === 'commands' && cfg[key] && typeof cfg[key] === 'object') {
            Object.keys(cfg[key]).forEach(cmd => {
                const cmdDisplayName = cmd === 'check_balance' ? 'Check Balance (owo cash)' : formatCfgLabel(cmd);
                cats.push({
                    id: `cmd-${cmd}`,
                    name: cmdDisplayName,
                    hint: CONFIG_CMD_HINTS[cmd] || `${cmdDisplayName} command options`,
                    path: `commands.${cmd}`,
                    data: cfg[key][cmd]
                });
            });
        } else if (typeof cfg[key] === 'object' && cfg[key] !== null && !Array.isArray(cfg[key])) {
            cats.push({
                id: `cat-${key}`,
                name: CONFIG_CATEGORY_LABELS[key] || formatCfgLabel(key),
                hint: CONFIG_CATEGORY_HINTS[key] || `${formatCfgLabel(key)} settings`,
                path: key,
                data: cfg[key]
            });
        }
    });

    return cats;
}

function renderSettings(cfg) {
    const cats = buildConfigCategories(cfg);
    const grid = document.getElementById('settings-grid');
    if (!cats.length) {
        if (grid) grid.innerHTML = '<div class="cfg-empty">No settings loaded.</div>';
        return;
    }

    if (!activeConfigCategory || !cats.find(c => c.id === activeConfigCategory)) {
        activeConfigCategory = cats.find(c => c.id === 'cat-core')?.id
            || cats.find(c => c.id === 'cat-response_handling')?.id
            || cats[0].id;
    }

    const countEl = document.getElementById('cfg-sections-count');
    if (countEl) countEl.textContent = `Sections (${cats.length})`;

    renderConfigNav(cats);
    if (configSearchQuery) {
        renderConfigSearchResults(cfg, configSearchQuery);
    } else {
        renderConfigPanel(cfg);
    }
}

function renderConfigNav(cats) {
    const nav = document.getElementById('config-nav-list');
    if (!nav) return;
    nav.innerHTML = cats.map(cat => {
        const hasOverride = categoryHasOverride(cat);
        return `
            <button type="button" class="cfg-nav-item ${cat.id === activeConfigCategory && !configSearchQuery ? 'active' : ''}"
                data-category-id="${escapeAttr(cat.id)}" onclick="selectConfigCategory('${escapeAttr(cat.id)}')">
                <div class="cfg-nav-item-top">
                    <span>${escapeHtml(cat.name)}</span>
                    ${hasOverride ? '<span class="cfg-nav-override-dot" title="Contains custom overrides"></span>' : ''}
                </div>
                <span class="cfg-nav-hint">${escapeHtml(cat.hint)}</span>
            </button>
        `;
    }).join('');
}

function selectConfigCategory(categoryId) {
    configSearchQuery = '';
    const input = document.getElementById('config-search');
    const clearBtn = document.getElementById('config-search-clear');
    if (input) input.value = '';
    if (clearBtn) clearBtn.hidden = true;
    activeConfigCategory = categoryId;
    renderSettings(currentConfig);
}

window.clearConfigSearch = function () {
    configSearchQuery = '';
    const input = document.getElementById('config-search');
    const clearBtn = document.getElementById('config-search-clear');
    if (input) input.value = '';
    if (clearBtn) clearBtn.hidden = true;
    renderSettings(currentConfig);
};

window.filterConfigSearch = function (query) {
    configSearchQuery = (query || '').trim().toLowerCase();
    const clearBtn = document.getElementById('config-search-clear');
    if (clearBtn) clearBtn.hidden = !configSearchQuery;
    document.querySelectorAll('.cfg-nav-item').forEach(el => {
        el.classList.toggle('active', !configSearchQuery && el.dataset.categoryId === activeConfigCategory);
    });
    if (!currentConfig || !Object.keys(currentConfig).length) return;
    if (configSearchQuery) {
        renderConfigSearchResults(currentConfig, configSearchQuery);
    } else {
        renderConfigPanel(currentConfig);
    }
};

function renderConfigPanel(cfg) {
    const grid = document.getElementById('settings-grid');
    const titles = document.getElementById('config-panel-titles');
    const cats = buildConfigCategories(cfg);
    const cat = cats.find(c => c.id === activeConfigCategory) || cats[0];
    if (!cat || !grid) return;

    if (titles) {
        titles.innerHTML = `<h2>${escapeHtml(cat.name)}</h2><p>${escapeHtml(cat.hint)}</p>`;
    }

    const panelOn = cat.data?.enabled !== false;
    const bodyHtml = cat.isResponseGroup
        ? `<div class="cfg-section"><div class="cfg-section-head">Response &amp; Stall Recovery</div><div class="cfg-section-rows">${renderCategoryFlat(cat.data, '', cat.name, 0, true)}</div></div>`
        : renderCategoryFlat(cat.data, cat.path, cat.name, 0, true);

    grid.innerHTML = `<div class="cfg-panel-body ${panelOn ? '' : 'cfg-panel-disabled'}">${bodyHtml}</div>`;
    applyDisabledPanelState(grid);
}

function categoryMatchesSearch(cat, query) {
    const q = query.toLowerCase();
    if (cat.name.toLowerCase().includes(q)) return true;
    if (cat.hint.toLowerCase().includes(q)) return true;
    if (cat.path.toLowerCase().includes(q)) return true;
    const hits = [];
    collectConfigMatches(cat.data, cat.path, cat.name, [], q, hits);
    return hits.length > 0;
}

function searchMatchScore(cat, query) {
    const q = query.toLowerCase();
    const name = cat.name.toLowerCase();
    if (name === q) return 0;
    if (name.startsWith(q)) return 1;
    if (name.includes(q)) return 2;
    if (cat.path.toLowerCase().includes(q)) return 3;
    return 4;
}

function renderConfigSearchResults(cfg, query) {
    const grid = document.getElementById('settings-grid');
    const cats = buildConfigCategories(cfg);
    const matching = cats.filter(cat => categoryMatchesSearch(cat, query));
    matching.sort((a, b) => searchMatchScore(a, query) - searchMatchScore(b, query));

    const titles = document.getElementById('config-panel-titles');
    if (titles) {
        titles.innerHTML = `
            <h2>Search Results</h2>
            <p>Sections matching "${escapeHtml(query)}" (${matching.length})</p>
        `;
    }
    if (!matching.length) {
        grid.innerHTML = `<div class="cfg-empty">No settings match <mark>${escapeHtml(query)}</mark>. Try <mark>webhook</mark>, <mark>gem</mark>, <mark>hunt</mark>, or <mark>captcha</mark>.</div>`;
        return;
    }

    let html = '';
    matching.forEach(cat => {
        const panelOn = cat.data?.enabled !== false;
        const inner = cat.isResponseGroup
            ? `<div class="cfg-section"><div class="cfg-section-rows">${renderCategoryFlat(cat.data, '', cat.name, 0, true)}</div></div>`
            : renderCategoryFlat(cat.data, cat.path, cat.name, 0, true);
        html += `
            <div class="cfg-search-group">
                <div class="cfg-search-group-title">${escapeHtml(cat.name)}</div>
                <p class="cfg-search-group-hint">${escapeHtml(cat.hint)}</p>
                <div class="cfg-panel-body ${panelOn ? '' : 'cfg-panel-disabled'}">${inner}</div>
            </div>
        `;
    });
    grid.innerHTML = html;
    applyDisabledPanelState(grid);
}

function applyDisabledPanelState(root) {
    if (!root) return;
    root.querySelectorAll('.cfg-panel-disabled, .cfg-section-disabled').forEach(block => {
        block.querySelectorAll('input, button, select').forEach(el => {
            if (!el.closest('[data-master-row="1"]')) {
                el.disabled = true;
            }
        });
        block.querySelectorAll('.neura-toggle:not([data-master-toggle])').forEach(el => {
            el.style.pointerEvents = 'none';
        });
    });
}

const WEBHOOK_EVENT_META = [
    { key: 'rare_pet', label: 'Bắt được Pet hiếm (Rare Pet)', hint: 'Gửi thông báo khi bắt được pet thuộc các dòng S, L, F, H, d, B đã chọn' },
    { key: 'captcha', label: 'Cảnh báo Captcha (Captcha Detected)', hint: 'Gửi cảnh báo ngay khi gặp Image Captcha hoặc Web hCaptcha' },
    { key: 'daily', label: 'Nhận Daily (Daily Claimed)', hint: 'Thông báo khi nhận phần thưởng owo daily thành công' },
    { key: 'boss', label: 'Nhận đánh Boss (Boss Battle)', hint: 'Thông báo khi tài khoản tham gia trận Boss thành công' },
    { key: 'rare_boxes', label: 'Nhận Fabled Lootbox / Boss Crate / Crate / Lootbox', hint: 'Thông báo khi nhận vật phẩm quý từ sự kiện hoặc hoàn thành quest' },
    { key: 'vote', label: 'Thông báo Vote (Top.gg Vote)', hint: 'Thông báo kèm bộ đếm lượt vote tích lũy và thời gian vote' }
];

const WEBHOOK_PET_RANKS_META = [
    { code: 'S', emoji: '🌟', label: 'Special' },
    { code: 'L', emoji: '🐉', label: 'Legendary' },
    { code: 'F', emoji: '🔥', label: 'Fabled' },
    { code: 'H', emoji: '👁️', label: 'Hidden' },
    { code: 'd', emoji: '🌀', label: 'Distorted' },
    { code: 'B', emoji: '🤖', label: 'Bot' }
];

function renderWebhookPanel(obj, parentEnabled = true) {
    const wh = (obj && typeof obj === 'object') ? obj : {};
    const masterOn = wh.enabled !== false;
    const selfEnabled = parentEnabled && masterOn;
    const dis = selfEnabled ? '' : ' disabled';

    const urlOverridden = isFieldOverridden('webhook.url');
    const enabledOverridden = isFieldOverridden('webhook.enabled');
    const ranksOverridden = isFieldOverridden('webhook.pet_ranks');
    const pingToggleOverridden = isFieldOverridden('webhook.ping_on_captcha');
    const pingUidOverridden = isFieldOverridden('webhook.ping_user_id');

    const selectedRanks = Array.isArray(wh.pet_ranks)
        ? wh.pet_ranks.map(r => (String(r).toLowerCase() === 'd' ? 'd' : String(r).toUpperCase()))
        : ['S', 'L', 'F', 'H', 'd', 'B'];
    const allRanksSelected = WEBHOOK_PET_RANKS_META.every(r => selectedRanks.includes(r.code));

    const eventsObj = (wh.events && typeof wh.events === 'object') ? wh.events : {};
    const eventsHtml = WEBHOOK_EVENT_META.map(ev => {
        const evPath = `webhook.events.${ev.key}`;
        const evVal = eventsObj[ev.key] !== false;
        const evOverridden = isFieldOverridden(evPath);
        return `
            <div class="cfg-row ${evOverridden ? 'cfg-row-overridden' : ''} ${selfEnabled ? '' : 'cfg-row-disabled'}" data-search="${escapeAttr(evPath + ' ' + ev.label)}" data-path="${escapeAttr(evPath)}">
                <div class="cfg-row-label">
                    <div class="cfg-label-line">
                        <span class="cfg-label-text">${escapeHtml(ev.label)}</span>
                        ${evOverridden ? '<span class="cfg-override-pill">Custom</span>' : ''}
                    </div>
                    <span class="cfg-row-hint">${escapeHtml(ev.hint)}</span>
                </div>
                <div class="cfg-row-control">
                    ${renderNeuraToggle(evPath, evVal, selfEnabled, false)}
                </div>
            </div>
        `;
    }).join('');

    const rankCheckboxesHtml = WEBHOOK_PET_RANKS_META.map(r => {
        const checked = selectedRanks.includes(r.code);
        return `
            <label class="cfg-rank-chip ${checked ? 'selected' : ''} ${selfEnabled ? '' : 'cfg-tier-locked'}">
                <input type="checkbox" value="${escapeAttr(r.code)}" ${checked ? 'checked' : ''}${dis}
                    onchange="toggleWebhookPetRank('${escapeAttr(r.code)}', this.checked)">
                <span class="cfg-rank-emoji">${r.emoji}</span>
                <span class="cfg-rank-code">[${escapeHtml(r.code)}]</span>
                <span class="cfg-rank-name">${escapeHtml(r.label)}</span>
            </label>
        `;
    }).join('');

    return `
        <div class="cfg-section" id="cfg-webhook-core-section">
            <div class="cfg-section-head">
                <span>Discord Webhook (Neura-Self)</span>
                <span class="cfg-override-pill" style="display:${(urlOverridden || enabledOverridden) ? 'inline-block' : 'none'};">Custom</span>
            </div>
            <div class="cfg-section-rows">
                <div class="cfg-row ${enabledOverridden ? 'cfg-row-overridden' : ''}" data-master-row="1" data-search="webhook.enabled master switch" data-path="webhook.enabled">
                    <div class="cfg-row-label">
                        <div class="cfg-label-line">
                            <span class="cfg-label-text">Bật Discord Webhook (Master Switch)</span>
                            ${enabledOverridden ? '<span class="cfg-override-pill">Custom</span>' : ''}
                        </div>
                        <span class="cfg-row-hint">Thông báo khởi động hệ thống (system_startup) luôn tự động gửi khi bật Webhook và có URL hợp lệ</span>
                    </div>
                    <div class="cfg-row-control">
                        ${renderNeuraToggle('webhook.enabled', masterOn, parentEnabled, true)}
                    </div>
                </div>
                <div class="cfg-row ${urlOverridden ? 'cfg-row-overridden' : ''} ${selfEnabled ? '' : 'cfg-row-disabled'}" data-search="webhook.url discord webhook" data-path="webhook.url">
                    <div class="cfg-row-label">
                        <div class="cfg-label-line">
                            <span class="cfg-label-text">Webhook URL</span>
                            ${urlOverridden ? '<span class="cfg-override-pill">Custom</span>' : ''}
                        </div>
                        <span class="cfg-row-hint">URL Discord Webhook dùng chung cho toàn bộ thông báo Neura-Self (#DC2626)</span>
                    </div>
                    <div class="cfg-row-control cfg-row-control-wide">
                        <div class="cfg-webhook-actions" style="width:100%; max-width:460px;">
                            <div class="secret-input-group" style="flex:1; min-width:220px;">
                                <input type="password" id="cfg-webhook-url" class="cfg-input mono"
                                    value="${escapeAttr(wh.url || '')}"${dis}
                                    placeholder="https://discord.com/api/webhooks/..."
                                    onchange="updateDeepVal('webhook.url', this.value.trim())">
                                <button type="button" class="secret-toggle-btn"
                                    onclick="toggleInputVisibility('cfg-webhook-url', this)"${dis}>Show</button>
                            </div>
                            <button type="button" class="btn-control primary" id="btn-test-single-webhook"
                                onclick="testSingleWebhook(this)"${dis}>
                                <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/flask.svg');"></span>
                                <span class="btn-text">Test Webhook</span>
                            </button>
                        </div>
                    </div>
                </div>
                <div id="cfg-webhook-test-status" class="cfg-webhook-status" style="display:none;"></div>
            </div>
        </div>

        <div class="cfg-section ${selfEnabled ? '' : 'cfg-section-disabled'}" id="cfg-webhook-events-section">
            <div class="cfg-section-head">
                <span>Sự Kiện Thông Báo (6 Events)</span>
            </div>
            <div class="cfg-section-rows">
                ${eventsHtml}
            </div>
        </div>

        <div class="cfg-section ${selfEnabled ? '' : 'cfg-section-disabled'}" id="cfg-webhook-ranks-section">
            <div class="cfg-section-head">
                <span>Dòng Pet Hiếm Cần Báo (S · L · F · H · d · B)</span>
                <div style="display:flex; align-items:center; gap:8px;">
                    ${ranksOverridden ? '<span class="cfg-override-pill">Custom</span>' : ''}
                    <button type="button" class="cfg-rank-all-btn ${allRanksSelected ? 'active' : ''}"${dis}
                        onclick="toggleAllWebhookPetRanks(${!allRanksSelected})">
                        ${allRanksSelected ? 'Bỏ chọn tất cả' : 'Chọn tất cả / Select All'}
                    </button>
                </div>
            </div>
            <div class="cfg-rank-grid" data-search="webhook.pet_ranks rare pet S L F H d B" data-path="webhook.pet_ranks">
                ${rankCheckboxesHtml}
            </div>
        </div>

        <div class="cfg-section ${selfEnabled ? '' : 'cfg-section-disabled'}" id="cfg-webhook-captcha-ping-section">
            <div class="cfg-section-head">
                <span>Cài Đặt Ping Captcha</span>
            </div>
            <div class="cfg-section-rows">
                <div class="cfg-row ${pingToggleOverridden ? 'cfg-row-overridden' : ''}" data-search="webhook.ping_on_captcha" data-path="webhook.ping_on_captcha">
                    <div class="cfg-row-label">
                        <div class="cfg-label-line">
                            <span class="cfg-label-text">Tự động ping người dùng khi có Captcha (ping_on_captcha)</span>
                            ${pingToggleOverridden ? '<span class="cfg-override-pill">Custom</span>' : ''}
                        </div>
                        <span class="cfg-row-hint">Chỉ tag &lt;@UserID&gt; khi gặp Captcha nếu công tắc này được bật</span>
                    </div>
                    <div class="cfg-row-control">
                        ${renderNeuraToggle('webhook.ping_on_captcha', Boolean(wh.ping_on_captcha), selfEnabled, false)}
                    </div>
                </div>
                <div class="cfg-row ${pingUidOverridden ? 'cfg-row-overridden' : ''}" data-search="webhook.ping_user_id" data-path="webhook.ping_user_id">
                    <div class="cfg-row-label">
                        <div class="cfg-label-line">
                            <span class="cfg-label-text">Discord User ID cần Ping (ping_user_id)</span>
                            ${pingUidOverridden ? '<span class="cfg-override-pill">Custom</span>' : ''}
                        </div>
                        <span class="cfg-row-hint">ID tài khoản Discord sẽ được mention khi phát hiện Captcha</span>
                    </div>
                    <div class="cfg-row-control">
                        <input type="text" class="cfg-input mono" value="${escapeAttr(wh.ping_user_id || '')}"${dis}
                            placeholder="Nhập Discord User ID..."
                            onchange="updateDeepVal('webhook.ping_user_id', this.value.trim())">
                    </div>
                </div>
            </div>
        </div>
    `;
}

window.toggleWebhookPetRank = function (rankCode, isChecked) {
    const order = ['S', 'L', 'F', 'H', 'd', 'B'];
    const cur = getDeep(currentConfig, ['webhook', 'pet_ranks']);
    let next = Array.isArray(cur)
        ? cur.map(r => (String(r).toLowerCase() === 'd' ? 'd' : String(r).toUpperCase())).filter(r => order.includes(r))
        : [...order];
    if (isChecked) {
        if (!next.includes(rankCode)) next.push(rankCode);
    } else {
        next = next.filter(r => r !== rankCode);
    }
    next.sort((a, b) => order.indexOf(a) - order.indexOf(b));
    setDeep(currentConfig, ['webhook', 'pet_ranks'], next);
    renderSettings(currentConfig);
    checkDirty();
};

window.toggleAllWebhookPetRanks = function (selectAll) {
    const order = ['S', 'L', 'F', 'H', 'd', 'B'];
    setDeep(currentConfig, ['webhook', 'pet_ranks'], selectAll ? [...order] : []);
    renderSettings(currentConfig);
    checkDirty();
};

window.testSingleWebhook = async function (btn) {
    const statusBox = document.getElementById('cfg-webhook-test-status');
    const urlInput = document.getElementById('cfg-webhook-url');
    const webhookUrl = urlInput ? urlInput.value.trim() : (getDeep(currentConfig, ['webhook', 'url']) || '').trim();

    if (!webhookUrl) {
        if (statusBox) {
            statusBox.style.display = 'block';
            statusBox.className = 'cfg-webhook-status error';
            statusBox.textContent = 'Enter a Discord Webhook URL before testing.';
        }
        showToast('Enter a Webhook URL first', 'warning');
        return;
    }

    await withButtonLock(btn, async () => {
        try {
            const payload = {
                account_id: (configMode === 'per_account' ? configAccountId : currentAccountId) || null,
                webhook_url: webhookUrl
            };
            const res = await fetch('/api/webhook/test', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            const data = await res.json();
            if (statusBox) {
                statusBox.style.display = 'block';
                statusBox.className = `cfg-webhook-status ${data.success ? 'ok' : 'error'}`;
                statusBox.textContent = data.success
                    ? `Delivered (HTTP ${data.status}): ${data.message}`
                    : `Delivery failed (HTTP ${data.status || 400}): ${data.message}`;
            }
            showToast(data.message || (data.success ? 'Webhook delivered' : 'Webhook test failed'), data.success ? 'success' : 'error');
        } catch (err) {
            if (statusBox) {
                statusBox.style.display = 'block';
                statusBox.className = 'cfg-webhook-status error';
                statusBox.textContent = `Request error: ${err.message}`;
            }
            showToast('Webhook test request failed', 'error');
        }
    }, 'Testing...');
};

function renderCategoryFlat(obj, path, categoryName, depth = 0, parentEnabled = true) {
    if (!obj || typeof obj !== 'object') return '';

    if (path === 'webhook') {
        return renderWebhookPanel(obj, parentEnabled);
    }

    if (path === 'commands.boss' || path === 'boss') {
        const selfEnabled = parentEnabled && (obj.enabled !== false || !('enabled' in obj));
        let h = '';
        h += `
            <div class="cfg-section ${depth > 0 ? 'cfg-section-nested' : ''}">
                <div class="cfg-section-head">General Options</div>
                <div class="cfg-section-rows">
                    ${renderField(`${path}.enabled`, { l: 'enabled', type: 'toggle', master: true }, obj.enabled ?? true, false, parentEnabled)}
                    ${renderField(`${path}.join_chance`, { l: 'join_chance' }, obj.join_chance ?? 100, false, selfEnabled)}
                    ${renderField(`${path}.no_ticket_cooldown_seconds`, { l: 'no_ticket_cooldown_seconds' }, obj.no_ticket_cooldown_seconds ?? 3600, false, selfEnabled)}
                </div>
            </div>
        `;
        h += `
            <div class="cfg-section ${depth > 0 ? 'cfg-section-nested' : ''} ${selfEnabled ? '' : 'cfg-section-disabled'}">
                <div class="cfg-section-head">Guilds Filter</div>
                <div class="cfg-section-rows">
                    ${renderField(`${path}.join_all_guilds`, { l: 'join_all_guilds', type: 'toggle' }, obj.join_all_guilds ?? false, false, selfEnabled)}
                    ${renderField(`${path}.ignore_all_guilds`, { l: 'ignore_all_guilds', type: 'toggle' }, obj.ignore_all_guilds ?? false, false, selfEnabled)}
                    ${renderField(`${path}.allowed_guilds`, { l: 'allowed_guilds', type: 'list' }, obj.allowed_guilds ?? [], false, selfEnabled)}
                    ${renderField(`${path}.ignore_guilds`, { l: 'ignore_guilds', type: 'list' }, obj.ignore_guilds ?? [], false, selfEnabled)}
                </div>
            </div>
        `;
        h += `
            <div class="cfg-section ${depth > 0 ? 'cfg-section-nested' : ''} ${selfEnabled ? '' : 'cfg-section-disabled'}">
                <div class="cfg-section-head">Boss Channel</div>
                <div class="cfg-section-rows">
                    ${renderField(`${path}.enable_boss_channel`, { l: 'enable_boss_channel', type: 'toggle' }, obj.enable_boss_channel ?? false, false, selfEnabled)}
                    ${renderField(`${path}.boss_channel`, { l: 'boss_channel', type: 'list' }, obj.boss_channel ?? [], false, selfEnabled)}
                </div>
            </div>
        `;
        h += `
            <div class="cfg-section ${depth > 0 ? 'cfg-section-nested' : ''} ${selfEnabled ? '' : 'cfg-section-disabled'}">
                <div class="cfg-section-head">All-In Ticket</div>
                <div class="cfg-section-rows">
                    ${renderField(`${path}.all_in_enabled`, { l: 'all_in_enabled', type: 'toggle' }, obj.all_in_enabled ?? false, false, selfEnabled)}
                    ${renderField(`${path}.all_in_guilds`, { l: 'all_in_guilds', type: 'list' }, obj.all_in_guilds ?? [], false, selfEnabled)}
                </div>
            </div>
        `;
        return h;
    }

    let h = '';
    const keys = Object.keys(obj);
    const isTiers = path.includes('tiers');
    const isTypes = path.includes('types');

    if (isTiers) {
        const tierOrder = ['common', 'uncommon', 'rare', 'epic', 'mythical', 'legendary', 'fabled'];
        keys.sort((a, b) => tierOrder.indexOf(a) - tierOrder.indexOf(b));
    }

    if (isTiers || isTypes) {
        h += `<div class="cfg-tier-grid gem-tier-group${isTypes ? ' types-grid' : ''}">`;
        keys.forEach(key => {
            if (typeof obj[key] === 'boolean') {
                h += renderTierChip(`${path}.${key}`, key, obj[key], parentEnabled);
            }
        });
        h += '</div>';
        return h;
    }

    const selfEnabled = parentEnabled && (obj.enabled !== false || !('enabled' in obj));

    keys.forEach(key => {
        const val = obj[key];
        const fullPath = path ? `${path}.${key}` : key;
        const isMasterToggle = key === 'enabled' && typeof val === 'boolean';

        if (fullPath === 'commands.shop.itemsToBuy' || fullPath === 'farming.shop.items_to_buy') {
            h += renderRingSelection(fullPath, val, selfEnabled);
        } else if (fullPath === 'security.captcha_solver') {
            const solverEnabled = val && val.enabled !== false;
            h += `
                <div class="cfg-section cfg-section-nested ${solverEnabled ? '' : 'cfg-section-disabled'}" id="cfg-captcha-solver-section">
                    <div class="cfg-section-head">Captcha Solver</div>
                    <div class="cfg-section-rows">${renderCaptchaSolverWidget(val || {}, fullPath, selfEnabled)}</div>
                </div>
            `;
        } else if (typeof val === 'boolean') {
            h += renderField(fullPath, { l: key, type: 'toggle', master: isMasterToggle }, val, false, isMasterToggle ? parentEnabled : selfEnabled);
        } else if (Array.isArray(val) && val.length === 2 && typeof val[0] === 'number') {
            h += renderField(fullPath, { l: key, type: 'range' }, val, false, selfEnabled);
        } else if (typeof val === 'object' && val !== null && !Array.isArray(val)) {
            const nested = depth > 0;
            const sectionOn = selfEnabled && (val.enabled !== false || !('enabled' in val));
            h += `
                <div class="cfg-section ${nested ? 'cfg-section-nested' : ''} ${sectionOn ? '' : 'cfg-section-disabled'}">
                    <div class="cfg-section-head">${escapeHtml(formatCfgLabel(key))}</div>
                    <div class="cfg-section-rows">${renderCategoryFlat(val, fullPath, categoryName, depth + 1, selfEnabled)}</div>
                </div>
            `;
        } else if (isSelectField(fullPath)) {
            h += renderSelectDropdown(fullPath, val, selfEnabled);
        } else {
            const isSecret = isSecretField(fullPath, key);
            h += renderField(fullPath, { l: key, type: isSecret ? 'password' : 'text' }, val, false, selfEnabled);
        }
    });

    if (depth === 0 && !path.includes('.') && !['core', 'multi_account', 'stealth', 'security', 'auto_vote', 'reactionBot', 'level_grind', 'utilities', 'gambling'].includes(path) && path !== '') {
        // Wrap command panels neatly in a card if top-level rows weren't wrapped
        if (!h.trim().startsWith('<div class="cfg-section')) {
            return `<div class="cfg-section"><div class="cfg-section-head">${escapeHtml(categoryName)}</div><div class="cfg-section-rows">${h}</div></div>`;
        }
    } else if (depth === 0 && ['core', 'multi_account', 'stealth', 'security', 'auto_vote', 'reactionBot', 'level_grind', 'gambling'].includes(path)) {
        // Group top-level direct rows cleanly inside a section card while keeping nested sections separate
        return wrapLooseRows(h, categoryName);
    }

    return h;
}

function wrapLooseRows(html, heading) {
    const tmp = document.createElement('div');
    tmp.innerHTML = html;
    const out = [];
    let looseBuf = [];
    const flush = () => {
        if (looseBuf.length) {
            out.push(`<div class="cfg-section"><div class="cfg-section-head">${escapeHtml(heading)}</div><div class="cfg-section-rows">${looseBuf.join('')}</div></div>`);
            looseBuf = [];
        }
    };
    Array.from(tmp.children).forEach(child => {
        if (child.classList.contains('cfg-section')) {
            flush();
            out.push(child.outerHTML);
        } else {
            looseBuf.push(child.outerHTML);
        }
    });
    flush();
    return out.join('');
}

function isSecretField(path, key) {
    const k = String(key || '').toLowerCase();
    if (path.includes('api_keys.')) return true;
    return k.includes('api_key') || k === 'webhook_url' || k === 'proxy';
}

function isListField(path) {
    const name = path.split('.').pop();
    return ['channels', 'targets', 'active_commands', 'ignore_guilds', 'allowed_guilds', 'boss_channel', 'boss_channels', 'all_in_guilds', 'user_ids'].includes(name);
}

function isSelectField(path) {
    const name = path.split('.').pop();
    return ['bet_strategy', 'speed_preset', 'typing_speed', 'service', 'turnstile_service', 'side'].includes(name);
}

function getSelectOptions(path) {
    if (path.endsWith('bet_strategy')) {
        return [
            { value: 'flat', label: 'Flat (Fixed bet amount)' },
            { value: 'martingale', label: 'Martingale (Double after loss)' }
        ];
    }
    if (path.endsWith('speed_preset') || path.endsWith('typing_speed')) {
        return [
            { value: 'fast', label: 'Fast (Quick typing)' },
            { value: 'medium', label: 'Medium (Balanced)' },
            { value: 'slow', label: 'Slow (Human-like)' }
        ];
    }
    if (path.endsWith('.service')) {
        return [
            { value: 'tiered', label: 'Tiered (Auto-fallback)' },
            { value: 'captchaly', label: 'Captchaly' },
            { value: 'yescaptcha', label: 'YesCaptcha' },
            { value: 'nopecha', label: 'NopeCHA' },
            { value: 'anticaptcha', label: 'Anti-Captcha' }
        ];
    }
    if (path.endsWith('turnstile_service')) {
        return [
            { value: '', label: 'Auto (Tiered Priority)' },
            { value: 'captchaly', label: 'Captchaly' },
            { value: 'yescaptcha', label: 'YesCaptcha' },
            { value: 'capsolver', label: 'CapSolver' }
        ];
    }
    if (path.endsWith('.side')) {
        return [
            { value: 'h', label: 'Heads (h)' },
            { value: 't', label: 'Tails (t)' }
        ];
    }
    return [];
}

function renderSelectDropdown(path, v, parentEnabled = true) {
    const options = getSelectOptions(path);
    const dis = parentEnabled ? '' : ' disabled';
    const label = formatCfgLabel(path.split('.').pop());
    const overridden = isFieldOverridden(path);
    const optsHtml = options.map(opt =>
        `<option value="${escapeAttr(opt.value)}" ${opt.value === v ? 'selected' : ''}>${escapeHtml(opt.label)}</option>`
    ).join('');
    return `
        <div class="cfg-row ${overridden ? 'cfg-row-overridden' : ''}" data-search="${escapeAttr(path)}" data-path="${escapeAttr(path)}">
            <div class="cfg-row-label">
                <div class="cfg-label-line">
                    <span class="cfg-label-text">${escapeHtml(label)}</span>
                    ${overridden ? '<span class="cfg-override-pill">Custom</span>' : ''}
                </div>
            </div>
            <div class="cfg-row-control">
                <select class="cfg-input cfg-select" ${dis} onchange="updateDeepVal('${escapeAttr(path)}', this.value)">
                    ${optsHtml}
                </select>
            </div>
        </div>
    `;
}

function renderTierChip(path, tierName, val, parentEnabled = true) {
    const off = !parentEnabled ? ' cfg-tier-locked' : '';
    return `
        <div class="gem-tier-item ${escapeAttr(tierName)} ${val ? 'selected' : ''}${off}" ${parentEnabled ? `onclick="toggleMod('${escapeAttr(path)}', this, event)"` : ''}
            role="button" aria-pressed="${Boolean(val)}" title="${val ? 'Enabled — click to disable' : 'Disabled — click to enable'}">
            <span class="gem-label">${escapeHtml(formatCfgLabel(tierName))}</span>
        </div>
    `;
}

function renderListInput(path, v, parentEnabled = true) {
    const items = Array.isArray(v) ? [...v] : (v && String(v).trim() ? String(v).split(',').map(s => s.trim()).filter(Boolean) : []);
    const tags = items.map((item, i) => `
        <span class="cfg-tag">
            <span class="cfg-tag-text">${escapeHtml(item)}</span>
            <button type="button" class="cfg-tag-remove" onclick="removeListItem('${escapeAttr(path)}', ${i}, event)" aria-label="Remove">&times;</button>
        </span>
    `).join('');
    const dis = parentEnabled ? '' : ' disabled';
    return `
        <div class="cfg-list-input" data-path="${escapeAttr(path)}">
            <div class="cfg-tags">${tags || '<span class="cfg-tags-empty">No items added</span>'}</div>
            <div class="cfg-list-add">
                <div class="cfg-input-wrap" style="flex:1;">
                    <input type="text" class="cfg-input mono" placeholder="Add value, press Enter" data-list-input="${escapeAttr(path)}"${dis}
                        onkeydown="if(event.key==='Enter'){addListItem('${escapeAttr(path)}', this, event);}">
                </div>
                <button type="button" class="cfg-add-btn" ${parentEnabled ? `onclick="addListItem('${escapeAttr(path)}', this.previousElementSibling.querySelector('input'), event)"` : 'disabled'}>Add</button>
            </div>
        </div>
    `;
}

window.addListItem = function (path, inputEl, ev) {
    if (ev) ev.preventDefault();
    if (!inputEl) return;
    const val = (inputEl.value || '').trim();
    if (!val) return;
    const keyPath = path.split('.');
    let list = getDeep(currentConfig, keyPath);
    if (!Array.isArray(list)) list = list ? String(list).split(',').map(s => s.trim()).filter(Boolean) : [];
    if (!list.includes(val)) list.push(val);
    setDeep(currentConfig, keyPath, list);
    inputEl.value = '';
    renderSettings(currentConfig);
    checkDirty();
};

window.removeListItem = function (path, index, ev) {
    if (ev) ev.stopPropagation();
    const keyPath = path.split('.');
    const list = getDeep(currentConfig, keyPath);
    if (!Array.isArray(list)) return;
    list.splice(index, 1);
    setDeep(currentConfig, keyPath, list);
    renderSettings(currentConfig);
    checkDirty();
};

function renderNeuraToggle(path, v, parentEnabled = true, isMaster = false) {
    const click = parentEnabled ? `onclick="toggleMod('${escapeAttr(path)}', this, event)"` : '';
    const master = isMaster ? ' data-master-toggle="1"' : '';
    return `
        <div class="neura-toggle ${v ? 'is-on' : ''}" role="switch" aria-checked="${Boolean(v)}" ${master} ${click}>
            <div class="neura-toggle-track">
                <span class="neura-toggle-thumb"></span>
            </div>
        </div>
    `;
}

function renderField(path, f, v, highlight = false, parentEnabled = true) {
    if (path === 'farming.shop.items_to_buy' || path === 'commands.shop.itemsToBuy') {
        return renderRingSelection(path, v, parentEnabled);
    }
    const label = formatCfgLabel(f.l);
    const overridden = isFieldOverridden(path);
    const hl = highlight ? ' cfg-row-highlight' : '';
    const ovCls = overridden ? ' cfg-row-overridden' : '';
    const locked = !parentEnabled && !f.master ? ' cfg-row-disabled' : '';
    const masterAttr = f.master ? ' data-master-row="1"' : '';
    const search = cfgSearchBlob(path, label, '', []);
    const ovBadge = overridden ? '<span class="cfg-override-pill">Custom</span>' : '';

    if (f.type === 'toggle') {
        return `
            <div class="cfg-row${hl}${ovCls}${locked}"${masterAttr} data-search="${escapeAttr(search)}" data-path="${escapeAttr(path)}">
                <div class="cfg-row-label">
                    <div class="cfg-label-line">
                        <span class="cfg-label-text">${escapeHtml(label)}</span>
                        ${ovBadge}
                    </div>
                </div>
                <div class="cfg-row-control">
                    ${renderNeuraToggle(path, v, parentEnabled, f.master)}
                </div>
            </div>
        `;
    }
    if (f.type === 'range' || (Array.isArray(v) && v.length === 2 && typeof v[0] === 'number')) {
        return `
            <div class="cfg-row cfg-row-range${hl}${ovCls}${locked}" data-search="${escapeAttr(search)}" data-path="${escapeAttr(path)}">
                <div class="cfg-row-label">
                    <div class="cfg-label-line">
                        <span class="cfg-label-text">${escapeHtml(label)}</span>
                        ${ovBadge}
                    </div>
                </div>
                <div class="cfg-range-pair">
                    <div class="cfg-range-item">${renderStepperInner(`${path}.0`, 'Min', v[0], '', parentEnabled)}</div>
                    <div class="cfg-range-item">${renderStepperInner(`${path}.1`, 'Max', v[1], '', parentEnabled)}</div>
                </div>
            </div>
        `;
    }
    if (isListField(path)) {
        return `
            <div class="cfg-row cfg-row-list${hl}${ovCls}${locked}" data-search="${escapeAttr(search)}" data-path="${escapeAttr(path)}">
                <div class="cfg-row-label">
                    <div class="cfg-label-line">
                        <span class="cfg-label-text">${escapeHtml(label)}</span>
                        ${ovBadge}
                    </div>
                </div>
                <div class="cfg-row-control cfg-row-control-wide">
                    ${renderListInput(path, v, parentEnabled)}
                </div>
            </div>
        `;
    }
    if (typeof v === 'string' || (Array.isArray(v) && typeof v[0] === 'string') || (Array.isArray(v) && v.length === 0)) {
        const display = Array.isArray(v) ? v.join(', ') : v;
        const isSecret = f.type === 'password';
        const inputType = isSecret ? 'password' : 'text';
        const dis = parentEnabled ? '' : ' disabled';
        const inputId = `cfg-input-${path.replace(/[^A-Za-z0-9_-]/g, '-')}`;
        const inputInner = isSecret
            ? `<div class="cfg-input-wrap secret-input-group">
                    <input type="password" id="${escapeAttr(inputId)}" class="cfg-input mono" value="${escapeAttr(display)}"${dis}
                        onchange="updateDeepVal('${escapeAttr(path)}', this.value)">
                    <button type="button" class="secret-toggle-btn" onclick="toggleInputVisibility('${escapeAttr(inputId)}', this)"${dis}>Show</button>
               </div>`
            : `<div class="cfg-input-wrap">
                    <input type="${inputType}" class="cfg-input" value="${escapeAttr(display)}"${dis}
                        onchange="updateDeepVal('${escapeAttr(path)}', this.value)">
               </div>`;
        return `
            <div class="cfg-row${hl}${ovCls}${locked}" data-search="${escapeAttr(search)}" data-path="${escapeAttr(path)}">
                <div class="cfg-row-label">
                    <div class="cfg-label-line">
                        <span class="cfg-label-text">${escapeHtml(label)}</span>
                        ${ovBadge}
                    </div>
                </div>
                <div class="cfg-row-control">${inputInner}</div>
            </div>
        `;
    }
    if (typeof v === 'number') {
        let unit = '';
        const key = f.l.toLowerCase();
        if (key.includes('cash') || key.includes('amount') || key.includes('bet') || key.includes('balance')
            || key.includes('rate') || key === 'join_chance' || key === 'max_bet' || key === 'max_length' || key === 'min_length'
            || key === 'wave_size' || key === 'backfill_limit' || key.includes('retries')) {
            unit = '';
        } else if (key.endsWith('_h') || key.endsWith('_hour') || key === 'interval_h') {
            unit = 'h';
        } else if (key.endsWith('_s') || key.endsWith('_sec') || key === 'interval_s' || key.includes('_seconds')) {
            unit = 's';
        } else if (key === 'interval_min' || key === 'duration_min') {
            unit = 'm';
        } else if (/^(reaction|key_delay|enter_delay)_(min|max)$/.test(key)) {
            unit = 's';
        } else if (['cooldown', 'interval', 'delay', 'duration'].some(k => key.includes(k))) {
            unit = 's';
        }
        const finalLabel = (path.includes('priorities') && f.l === 'radar') ? `${label} (1 = lowest)` : label;
        return `
            <div class="cfg-row${hl}${ovCls}${locked}" data-search="${escapeAttr(search)}" data-path="${escapeAttr(path)}">
                <div class="cfg-row-label">
                    <div class="cfg-label-line">
                        <span class="cfg-label-text">${escapeHtml(finalLabel)}</span>
                        ${ovBadge}
                    </div>
                </div>
                <div class="cfg-row-control">${renderStepperInner(path, '', v, unit, parentEnabled)}</div>
            </div>
        `;
    }
    const dis = parentEnabled ? '' : ' disabled';
    return `
        <div class="cfg-row${hl}${ovCls}${locked}" data-search="${escapeAttr(search)}" data-path="${escapeAttr(path)}">
            <div class="cfg-row-label">
                <div class="cfg-label-line">
                    <span class="cfg-label-text">${escapeHtml(label)}</span>
                    ${ovBadge}
                </div>
            </div>
            <div class="cfg-row-control">
                <div class="cfg-input-wrap">
                    <input type="text" class="cfg-input" value="${escapeAttr(v)}"${dis} onchange="updateDeepVal('${escapeAttr(path)}', this.value)">
                </div>
            </div>
        </div>
    `;
}

function renderStepperInner(path, label, value, unit = '', parentEnabled = true) {
    const labelHtml = label ? `<div class="cfg-label-text">${escapeHtml(formatCfgLabel(label))}</div>` : '';
    const dis = parentEnabled ? '' : ' disabled';
    return `
        ${labelHtml}
        <div class="cfg-stepper">
            <button type="button" class="cfg-stepper-btn" ${parentEnabled ? `onclick="updateStepper('${escapeAttr(path)}', -1, event)"` : 'disabled'} aria-label="Decrease">
                <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/minus.svg');"></span>
            </button>
            <input type="number" step="any" class="cfg-stepper-val" value="${escapeAttr(value)}"${dis} onchange="updateValueFromInput('${escapeAttr(path)}', this)">
            ${unit ? `<span class="cfg-stepper-unit">${escapeHtml(unit)}</span>` : ''}
            <button type="button" class="cfg-stepper-btn" ${parentEnabled ? `onclick="updateStepper('${escapeAttr(path)}', 1, event)"` : 'disabled'} aria-label="Increase">
                <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/plus.svg');"></span>
            </button>
        </div>
    `;
}

window.updateValueFromInput = function (path, input) {
    let val = parseFloat(input.value);
    if (isNaN(val)) val = 0;
    const parts = path.split('.');
    const lastPart = parts[parts.length - 1];
    if (parts.length > 1 && !isNaN(lastPart)) {
        const index = parseInt(parts.pop(), 10);
        updateArrVal(parts.join('.'), index, val);
    } else {
        updateDeepVal(path, val);
    }
};

window.updateStepper = function (path, delta, ev) {
    if (ev) ev.stopPropagation();
    const btn = ev.currentTarget;
    const input = btn.parentElement.querySelector('input');
    let val = parseFloat(input.value) || 0;
    val = Math.max(0, Math.round((val + delta) * 1000) / 1000);
    input.value = val;
    const parts = path.split('.');
    const lastPart = parts[parts.length - 1];
    if (parts.length > 1 && !isNaN(lastPart)) {
        const index = parseInt(parts.pop(), 10);
        updateArrVal(parts.join('.'), index, val);
    } else {
        updateDeepVal(path, val);
    }
};

function toggleMod(p, el, ev) {
    if (ev) ev.stopPropagation();
    const isGemTier = el.classList.contains('gem-tier-item');
    const isNeuraToggle = el.classList.contains('neura-toggle');
    const v = isGemTier
        ? !el.classList.contains('selected')
        : isNeuraToggle
            ? !el.classList.contains('is-on')
            : !el.classList.contains('on');

    setDeep(currentConfig, p.split('.'), v);

    let requireReRender = false;
    if (p === 'commands.boss.join_all_guilds' && v === true) {
        setDeep(currentConfig, ['commands', 'boss', 'ignore_all_guilds'], false);
        requireReRender = true;
    } else if (p === 'commands.boss.ignore_all_guilds' && v === true) {
        setDeep(currentConfig, ['commands', 'boss', 'join_all_guilds'], false);
        requireReRender = true;
    }

    if (isGemTier) {
        el.classList.toggle('selected', v);
        el.setAttribute('aria-pressed', String(v));
    } else if (isNeuraToggle) {
        el.classList.toggle('is-on', v);
        el.setAttribute('aria-checked', String(v));
        if (p.endsWith('.enabled') || p === 'log_owo_responses' || requireReRender || configMode === 'per_account') {
            renderSettings(currentConfig);
        }
    }
    checkDirty();
}

function updateDeepVal(p, v) {
    let val = v;
    const arrayFields = ['channels', 'targets', 'active_commands', 'ignore_guilds', 'allowed_guilds', 'boss_channel', 'boss_channels', 'all_in_guilds'];
    const fieldName = p.split('.').pop();
    if (arrayFields.includes(fieldName)) {
        val = String(v).split(',').map(item => item.trim()).filter(item => item !== '');
    } else if (typeof v === 'string' && !isNaN(v) && v.trim() !== '') {
        val = (v.trim().length < 15) ? Number(v) : v;
    }
    setDeep(currentConfig, p.split('.'), val);
    checkDirty();
}

function updateArrVal(p, i, v) {
    const a = getDeep(currentConfig, p.split('.'));
    if (Array.isArray(a)) {
        let val = v;
        if (typeof v === 'string' && !isNaN(v) && v.trim() !== '') {
            val = (v.trim().length < 15) ? Number(v) : v;
        }
        a[i] = val;
        checkDirty();
    }
}

window.saveAllConfigs = async function (btn = null) {
    const targetBtn = btn || document.getElementById('floating-save-btn');
    await withButtonLock(targetBtn, async () => {
        const q = (configMode === 'per_account' && configAccountId)
            ? `?id=${encodeURIComponent(configAccountId)}`
            : '';
        try {
            const res = await fetch(`/api/settings${q}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(currentConfig)
            });
            const data = await res.json();
            if (!res.ok || data.status !== 'success') {
                showToast(data.message || 'Failed to save settings', 'error');
                return;
            }
            const label = (configMode === 'per_account' && configAccountId)
                ? `Saved sparse override for ${configAccountId}`
                : 'Global settings saved';
            showToast(label, 'success');
            await loadConfig();
        } catch (_e) {
            showToast('Request failed while saving settings', 'error');
        }
    }, 'Saving...');
};

window.saveToAllConfigs = async function (btn = null) {
    if (!confirm('Apply these settings globally and clear all per-account overrides?')) return;
    const targetBtn = btn || document.getElementById('floating-save-all-btn');
    await withButtonLock(targetBtn, async () => {
        try {
            const q = configAccountId ? `?id=${encodeURIComponent(configAccountId)}&all=true` : '?all=true';
            const res = await fetch(`/api/settings${q}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(currentConfig)
            });
            const data = await res.json();
            if (res.ok && data.status === 'success') {
                showToast('Saved globally and cleared per-account overrides', 'success');
                await loadConfig();
            } else {
                showToast(data.message || 'Failed to apply globally', 'error');
            }
        } catch (_e) {
            showToast('Request failed while applying settings', 'error');
        }
    }, 'Applying...');
};

function renderRingSelection(path, selectedIds, parentEnabled = true) {
    const ringIds = [1, 2, 3, 4, 5, 6, 7];
    const lock = parentEnabled ? '' : ' cfg-ring-locked';
    const overridden = isFieldOverridden(path);
    const list = Array.isArray(selectedIds) ? selectedIds.map(Number) : (selectedIds ? [Number(selectedIds)] : []);
    let h = `<div class="cfg-ring-block${lock} ${overridden ? 'cfg-row-overridden' : ''}" data-search="shop ring itemsToBuy ${escapeAttr(path)}">
        <div class="cfg-label-line" style="margin-bottom:10px;">
            <span class="cfg-label-text">Shop Rings</span>
            ${overridden ? '<span class="cfg-override-pill">Custom</span>' : ''}
        </div>
        <div class="ring-selection-grid">`;
    ringIds.forEach(id => {
        const isSelected = list.includes(id);
        const ext = id >= 6 ? 'gif' : 'webp';
        h += `
            <div class="ring-item ${isSelected ? 'selected' : ''}" data-id="${id}" ${parentEnabled ? `onclick="selectRing('${escapeAttr(path)}', ${id}, this)"` : ''}>
                <img src="/static/assets/owo_rings/ring_${id}.${ext}" alt="Ring ${id}" title="Ring ${id}">
            </div>
        `;
    });
    h += '</div></div>';
    return h;
}

window.selectRing = function (path, id, el) {
    const parts = path.split('.');
    const cur = getDeep(currentConfig, parts);
    let next = Array.isArray(cur) ? cur.map(Number) : (cur ? [Number(cur)] : []);
    if (next.includes(id)) {
        next = next.filter(x => x !== id);
    } else {
        next.push(id);
        next.sort((a, b) => a - b);
    }
    setDeep(currentConfig, parts, next);
    el.classList.toggle('selected', next.includes(id));
    checkDirty();
};

function collectConfigMatches(obj, path, categoryName, sections, query, out) {
    if (!obj || typeof obj !== 'object') return;
    const keys = Object.keys(obj);
    const isTiers = path.includes('tiers');
    const isTypes = path.includes('types');
    if (isTiers) {
        const tierOrder = ['common', 'uncommon', 'rare', 'epic', 'mythical', 'legendary', 'fabled'];
        keys.sort((a, b) => tierOrder.indexOf(a) - tierOrder.indexOf(b));
    }
    keys.forEach(key => {
        const val = obj[key];
        const fullPath = path ? `${path}.${key}` : key;
        const label = formatCfgLabel(key);
        const blob = cfgSearchBlob(fullPath, label, categoryName, sections);
        if ((isTiers || isTypes) && typeof val === 'boolean') {
            if (blob.includes(query)) out.push({ categoryName });
        } else if (typeof val === 'boolean' || (Array.isArray(val) && val.length === 2 && typeof val[0] === 'number')) {
            if (blob.includes(query)) out.push({ categoryName });
        } else if (typeof val === 'object' && val !== null && !Array.isArray(val)) {
            collectConfigMatches(val, fullPath, categoryName, [...sections, label], query, out);
        } else if (blob.includes(query)) {
            out.push({ categoryName });
        }
    });
}
