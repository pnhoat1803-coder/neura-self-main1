/*
 * This file is part of NeuraSelf-UwU.
 * Copyright (c) 2025-Present Routo
 */

const CAPTCHA_SERVICES = {
    tiered:      { label: 'Tiered (Auto)', keyField: null,                  balanceUnit: '',        color: '#06B6D4', hint: 'Auto-cycles configured keys + Local ONNX fallback for classic text captchas.' },
    yescaptcha:  { label: 'YesCaptcha',    keyField: 'yescaptcha_api_key',  balanceUnit: 'pts',     color: '#F59E0B', hint: 'Paid service — requires >= 30 pts to auto-solve.' },
    nopecha:     { label: 'NopeCHA',       keyField: 'nopecha_api_key',     balanceUnit: 'credits', color: '#A855F7', hint: 'Free 100 credits daily — resets every day.' },
    anticaptcha: { label: 'Anti-Captcha',  keyField: 'anticaptcha_api_key', balanceUnit: '$',       color: '#10B981', hint: 'Paid service — supports hCaptcha Enterprise & ImageToText.' },
    captchaly:   { label: 'Captchaly',     keyField: 'captchaly_api_key',   balanceUnit: '$',       color: '#38BDF8', hint: 'Paid service — strict 120s solve times.' },
};

let pendingCaptchas = {};
let pendingInterval = null;
let _manualSolvePopup = null;
let _secFetching = false;

async function testSecurity(btn) {
    await withButtonLock(btn, async () => {
        const q = currentAccountId ? `?id=${encodeURIComponent(currentAccountId)}` : '';
        try {
            const res = await fetch(`/api/security/test${q}`, { method: 'POST' });
            const d = await res.json();
            if (res.ok && d.status === 'success') {
                showToast('Test security signals sent', 'success');
            } else {
                showToast(d.message || d.error || 'Security test failed', 'error');
            }
        } catch (_e) {
            showToast('Security test request failed', 'error');
        }
    }, 'Testing...');
}

async function fetchSecuritySummary() {
    const secView = document.getElementById('security');
    if (!secView || !secView.classList.contains('active-view')) return;
    const container = document.getElementById('security-accounts-grid');
    if (!container || _secFetching) return;
    _secFetching = true;

    try {
        if (!accountsList || !accountsList.length) {
            patchChildrenByKey(container, [], a => a.id, () => document.createElement('div'), () => {}, '<div class="no-data">No online accounts detected.</div>');
            return;
        }
        const results = await Promise.allSettled(
            accountsList.map(async acc => {
                const res = await fetch(`/api/stats?id=${encodeURIComponent(acc.id)}`);
                if (!res.ok) return null;
                const d = await res.json();
                return d && d.security ? { acc, d } : null;
            })
        );
        const items = results
            .filter(r => r.status === 'fulfilled' && r.value)
            .map(r => r.value);

        patchChildrenByKey(
            container,
            items,
            item => item.acc.id,
            (item) => {
                const card = document.createElement('div');
                card.className = 'sec-account-card';
                card.innerHTML = `
                    <div class="sec-acc-header">
                        <div class="sec-acc-info">
                            <div class="sec-avatar-slot"></div>
                            <div class="sec-acc-text">
                                <div class="sec-acc-name"></div>
                                <div class="sec-acc-id"></div>
                                <div class="sec-acc-status"></div>
                            </div>
                        </div>
                    </div>
                    <div class="sec-acc-stats">
                        <div class="sec-mini-stat">
                            <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/check-to-slot.svg'); color: var(--success);"></span>
                            <div class="val tabular-nums" data-sec="captchas">0</div>
                            <div class="lbl">Solved</div>
                        </div>
                        <div class="sec-mini-stat">
                            <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/user-slash.svg'); color: var(--danger);"></span>
                            <div class="val tabular-nums" data-sec="bans">0</div>
                            <div class="lbl">Bans</div>
                        </div>
                        <div class="sec-mini-stat">
                            <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/warning.svg'); color: var(--warning);"></span>
                            <div class="val tabular-nums" data-sec="warnings">0</div>
                            <div class="lbl">Warns</div>
                        </div>
                    </div>
                `;
                return card;
            },
            (card, item) => {
                const { acc, d } = item;
                const isActive = acc.id === currentAccountId;
                const isPaused = d.status === 'PAUSED';
                card.classList.toggle('selected', isActive);
                card.classList.toggle('alert-active', isPaused);

                const avSlot = card.querySelector('.sec-avatar-slot');
                if (avSlot && avSlot.dataset.avatarUrl !== String(acc.avatar || '')) {
                    avSlot.dataset.avatarUrl = String(acc.avatar || '');
                    avSlot.innerHTML = acc.avatar
                        ? `<img src="${escapeAttr(acc.avatar)}" class="account-avatar-lg" alt="">`
                        : `<span class="icon-svg account-avatar-lg account-avatar-fallback" style="--icon: url('/static/assets/neura_icons/discord.svg');"></span>`;
                }

                card.querySelector('.sec-acc-name').textContent = acc.username || 'Unknown';
                card.querySelector('.sec-acc-id').textContent = `UID · ${acc.id}`;
                const stEl = card.querySelector('.sec-acc-status');
                stEl.textContent = d.status || 'ONLINE';
                stEl.style.color = isPaused ? 'var(--danger)' : 'var(--success)';

                card.querySelector('[data-sec="captchas"]').textContent = String(d.security.captchas ?? 0);
                card.querySelector('[data-sec="bans"]').textContent = String(d.security.bans ?? 0);
                card.querySelector('[data-sec="warnings"]').textContent = String(d.security.warnings ?? 0);
            },
            '<div class="no-data">Scanning active accounts...</div>'
        );
    } finally {
        _secFetching = false;
    }
}

function renderCaptchaSolverWidget(cfg, basePath, parentEnabled) {
    const enabled = cfg.enabled !== false;
    const service = (cfg.service || (cfg.tiered ? 'tiered' : 'yescaptcha')).toLowerCase();
    const svcInfo = CAPTCHA_SERVICES[service] || CAPTCHA_SERVICES.yescaptcha;
    const dis = parentEnabled ? '' : ' disabled';
    const serviceOptions = Object.entries(CAPTCHA_SERVICES).map(([id, s]) =>
        `<option value="${escapeAttr(id)}" ${id === service ? 'selected' : ''}>${escapeHtml(s.label)}</option>`
    ).join('');

    let keyRowsHtml = '';
    if (svcInfo.keyField) {
        const apiKey = cfg[svcInfo.keyField] || '';
        const inputId = `csw-api-key-${service}`;
        keyRowsHtml = `
        <div class="cfg-row csw-key-row" data-path="${escapeAttr(basePath)}.${escapeAttr(svcInfo.keyField)}" id="csw-key-row">
            <div class="cfg-row-label">
                <span class="cfg-label-text">${escapeHtml(svcInfo.label)} API Key</span>
            </div>
            <div class="cfg-row-control">
                <div class="cfg-input-wrap secret-input-group">
                    <input type="password" id="${escapeAttr(inputId)}" class="cfg-input mono" value="${escapeAttr(apiKey)}"${dis}
                        placeholder="Paste ${escapeAttr(svcInfo.label)} API key..."
                        onchange="updateDeepVal('${escapeAttr(basePath)}.${escapeAttr(svcInfo.keyField)}', this.value)">
                    <button type="button" class="secret-toggle-btn" onclick="toggleInputVisibility('${escapeAttr(inputId)}', this)"${dis}>Show</button>
                </div>
            </div>
        </div>`;
    } else {
        keyRowsHtml = Object.entries(CAPTCHA_SERVICES)
            .filter(([, s]) => Boolean(s.keyField))
            .map(([id, s]) => {
                const kVal = cfg[s.keyField] || '';
                const inputId = `csw-api-key-${id}`;
                return `
        <div class="cfg-row csw-key-row" data-path="${escapeAttr(basePath)}.${escapeAttr(s.keyField)}">
            <div class="cfg-row-label">
                <span class="cfg-label-text">${escapeHtml(s.label)} API Key</span>
            </div>
            <div class="cfg-row-control">
                <div class="cfg-input-wrap secret-input-group">
                    <input type="password" id="${escapeAttr(inputId)}" class="cfg-input mono" value="${escapeAttr(kVal)}"${dis}
                        placeholder="Optional ${escapeAttr(s.label)} key..."
                        onchange="updateDeepVal('${escapeAttr(basePath)}.${escapeAttr(s.keyField)}', this.value)">
                    <button type="button" class="secret-toggle-btn" onclick="toggleInputVisibility('${escapeAttr(inputId)}', this)"${dis}>Show</button>
                </div>
            </div>
        </div>`;
            }).join('');
    }

    return `
        <div class="cfg-row" data-path="${escapeAttr(basePath)}.enabled">
            <div class="cfg-row-label"><span class="cfg-label-text">Enable Auto-Solver</span></div>
            <div class="cfg-row-control">${renderNeuraToggle(basePath + '.enabled', enabled, parentEnabled, true)}</div>
        </div>
        <div class="cfg-row csw-service-row" data-path="${escapeAttr(basePath)}.service">
            <div class="cfg-row-label">
                <span class="cfg-label-text">Solver Service</span>
                <span class="csw-service-hint">${escapeHtml(svcInfo.hint)}</span>
            </div>
            <div class="cfg-row-control">
                <div class="csw-dropdown-wrap">
                    <div class="csw-svc-dot" style="background:${escapeAttr(svcInfo.color)}"></div>
                    <select id="csw-service-select" class="csw-select" ${!enabled || !parentEnabled ? 'disabled' : ''}
                        onchange="updateCaptchaService(this.value)">
                        ${serviceOptions}
                    </select>
                </div>
            </div>
        </div>
        ${keyRowsHtml}
        <div class="cfg-row csw-balance-row">
            <div class="cfg-row-label"><span class="cfg-label-text">Live Solver Balance</span></div>
            <div class="cfg-row-control">
                <div class="csw-balance-wrap">
                    <span id="csw-balance-badge" class="csw-balance-badge" onclick="fetchCaptchaBalance()">
                        <span class="csw-balance-dot"></span>
                        <span id="csw-balance-text">Click to check</span>
                    </span>
                    <button type="button" class="csw-refresh-btn" onclick="fetchCaptchaBalance(this)" title="Refresh balance" aria-label="Refresh balance">
                        <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/sync.svg');"></span>
                    </button>
                </div>
            </div>
        </div>
    `;
}

window.updateCaptchaService = function (newService) {
    const basePath = 'security.captcha_solver';
    setDeep(currentConfig, `${basePath}.service`.split('.'), newService);
    setDeep(currentConfig, `${basePath}.tiered`.split('.'), newService === 'tiered');
    checkDirty();
    if (typeof renderSettings === 'function') renderSettings(currentConfig);
};

window.fetchCaptchaBalance = async function (btn = null) {
    const badge = document.getElementById('csw-balance-badge');
    const balText = document.getElementById('csw-balance-text');
    if (!badge || !balText) return;

    await withButtonLock(btn, async () => {
        balText.textContent = 'Checking...';
        badge.className = 'csw-balance-badge loading';
        try {
            const acct = (configMode === 'per_account' ? configAccountId : currentAccountId) || '';
            const q = acct ? `?id=${encodeURIComponent(acct)}` : '';
            const selectedService = (getDeep(currentConfig, 'security.captcha_solver.service'.split('.')) || 'yescaptcha').toLowerCase();
            const svcInfo = CAPTCHA_SERVICES[selectedService] || CAPTCHA_SERVICES.yescaptcha;
            const currentKey = svcInfo.keyField
                ? (getDeep(currentConfig, `security.captcha_solver.${svcInfo.keyField}`.split('.')) || '')
                : '';
            const res = await fetch(`/api/captcha/balance${q}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ service: selectedService, api_key: currentKey })
            });
            const d = await res.json();
            if (d.error || d.balance === null || d.balance === undefined) {
                balText.textContent = d.message || d.error || 'Error — check API key';
                badge.className = 'csw-balance-badge error';
            } else {
                const balance = d.balance;
                const unit = svcInfo.balanceUnit;
                let display;
                if (typeof balance === 'number') {
                    display = unit === '$' ? `$${balance.toFixed(2)}` : `${Math.round(balance).toLocaleString()} ${unit}`.trim();
                } else {
                    display = String(balance);
                }
                balText.textContent = display;
                badge.className = 'csw-balance-badge ok';
            }
        } catch (_e) {
            balText.textContent = 'Request failed';
            badge.className = 'csw-balance-badge error';
        }
    });
};

async function updatePendingCaptchas() {
    try {
        const res = await fetch('/api/captcha/pending');
        if (!res.ok) return;
        const data = await res.json();
        const pending = Array.isArray(data.pending) ? data.pending : [];
        const newPending = {};
        pending.forEach(p => {
            newPending[p.account_id] = {
                accountId: p.account_id,
                accountName: p.account_name || p.account_id,
                createdAt: p.created_at
            };
        });
        Object.keys(pendingCaptchas).forEach(id => {
            if (!newPending[id]) delete pendingCaptchas[id];
        });
        Object.keys(newPending).forEach(id => {
            if (!pendingCaptchas[id]) pendingCaptchas[id] = newPending[id];
        });
        updateNotificationUI();
    } catch (_e) {}
}

function updateNotificationUI() {
    const count = Object.keys(pendingCaptchas).length;
    const bell = document.getElementById('notification-bell');
    const badge = document.getElementById('notification-badge');
    if (bell && badge) {
        if (count > 0) {
            bell.classList.add('has-alert');
            badge.textContent = String(count);
            badge.style.display = 'block';
        } else {
            bell.classList.remove('has-alert');
            badge.style.display = 'none';
        }
    }
    renderPendingDropdown();
    renderSecurityCards();
}

function renderPendingDropdown() {
    const dropdown = document.getElementById('notification-dropdown');
    if (!dropdown) return;
    const list = Object.values(pendingCaptchas);
    const now = Date.now() / 1000;

    patchChildrenByKey(
        dropdown,
        list,
        p => p.accountId,
        (p) => {
            const row = document.createElement('div');
            row.className = 'pending-item';
            row.innerHTML = `
                <span class="pending-name"></span>
                <span class="pending-timer"></span>
                <button type="button" class="btn-proxy-sm solve-btn">Solve</button>
            `;
            row.querySelector('.solve-btn').addEventListener('click', (e) => triggerManualSolve(row.dataset.accountId, e.currentTarget));
            return row;
        },
        (row, p) => {
            row.dataset.accountId = p.accountId;
            const remaining = Math.max(0, 600 - (now - p.createdAt));
            row.className = `pending-item ${getUrgencyClass(remaining)}`;
            row.querySelector('.pending-name').textContent = p.accountName;
            row.querySelector('.pending-timer').textContent = formatTime(remaining);
        },
        '<div class="no-data">No pending captchas</div>'
    );
}

function renderSecurityCards() {
    const container = document.getElementById('captcha-cards-container');
    if (!container) return;
    const list = Object.values(pendingCaptchas);
    const now = Date.now() / 1000;

    patchChildrenByKey(
        container,
        list,
        p => p.accountId,
        () => {
            const card = document.createElement('div');
            card.className = 'captcha-card';
            card.innerHTML = `
                <div class="captcha-card-header">
                    <span class="captcha-account"></span>
                    <span class="captcha-timer"></span>
                </div>
                <div class="captcha-card-body">
                    <button type="button" class="btn-control gold" data-act="solve">Solve</button>
                    <button type="button" class="btn-control" data-act="dismiss">Dismiss</button>
                </div>
            `;
            card.querySelector('[data-act="solve"]').addEventListener('click', (e) => triggerManualSolve(card.dataset.accountId, e.currentTarget));
            card.querySelector('[data-act="dismiss"]').addEventListener('click', () => dismissCaptchaCard(card.dataset.accountId));
            return card;
        },
        (card, p) => {
            card.dataset.accountId = p.accountId;
            const remaining = Math.max(0, 600 - (now - p.createdAt));
            card.className = `captcha-card ${getUrgencyClass(remaining)}`;
            card.querySelector('.captcha-account').textContent = p.accountName;
            card.querySelector('.captcha-timer').textContent = formatTime(remaining);
        },
        '<div class="no-data">No pending captchas in queue.</div>'
    );
}

function dismissCaptchaCard(accountId) {
    if (pendingCaptchas[accountId]) {
        delete pendingCaptchas[accountId];
        updateNotificationUI();
    }
}

function getUrgencyClass(seconds) {
    if (seconds > 300) return 'urgency-green';
    if (seconds > 120) return 'urgency-yellow';
    if (seconds > 60) return 'urgency-orange';
    if (seconds > 30) return 'urgency-red';
    return 'urgency-critical';
}

function formatTime(seconds) {
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}m ${secs}s`;
}

window.triggerManualSolve = async function (accountId, btn = null) {
    await withButtonLock(btn, async () => {
        try {
            const res = await fetch('/api/captcha/oauth_url', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ account_id: accountId })
            });
            const data = await res.json();
            if (!data.success || !data.url) {
                showToast(data.error || 'Failed to get captcha URL', 'error');
                return;
            }
            const popup = window.open(data.url, '_blank', 'width=420,height=600,resizable=yes,scrollbars=yes');
            if (!popup) window.open(data.url, '_blank');
            else _manualSolvePopup = popup;
            showToast('Captcha verification opened in new window', 'info');
        } catch (_e) {
            showToast('Error opening captcha verification', 'error');
        }
    }, 'Opening...');
};

window.pollForCaptchas = async function () {
    await updatePendingCaptchas();
};

function startPendingTimer() {
    if (pendingInterval) clearInterval(pendingInterval);
    pendingInterval = setInterval(() => {
        if (!document.hidden && Object.keys(pendingCaptchas).length > 0) {
            renderPendingDropdown();
            renderSecurityCards();
        }
    }, 1000);
}

window.toggleNotificationDropdown = function () {
    const dropdown = document.getElementById('notification-dropdown');
    if (!dropdown) return;
    const isVisible = dropdown.style.display === 'block';
    dropdown.style.display = isVisible ? 'none' : 'block';
    if (!isVisible) {
        const closeDropdown = (e) => {
            const bell = document.getElementById('notification-bell');
            if (bell && !bell.contains(e.target) && !dropdown.contains(e.target)) {
                dropdown.style.display = 'none';
                document.removeEventListener('click', closeDropdown);
            }
        };
        setTimeout(() => document.addEventListener('click', closeDropdown), 0);
    }
};

window.cancelManualSolve = function () {
    if (_manualSolvePopup) {
        try { _manualSolvePopup.close(); } catch (_e) {}
        _manualSolvePopup = null;
    }
};

window.cancelEmbeddedCaptcha = window.cancelManualSolve;

startPendingTimer();
