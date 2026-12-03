/*
 * This file is part of NeuraSelf-UwU.
 * Copyright (c) 2025-Present Routo
 */

window.fetchAccounts = async function () {
    try {
        const res = await fetch('/api/accounts/list');
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        accountsList = Array.isArray(data) ? data : [];
        if (accountsList.length > 0) {
            if (!currentAccountId || !accountsList.find(a => a.id === currentAccountId)) {
                currentAccountId = accountsList[0].id;
            }
        } else {
            currentAccountId = null;
        }
        setLiveConnectionState(document.hidden ? 'paused' : 'live');
        updateFleetHealthBar(accountsList);
        renderAccountGrid();
        updateGlobalAccountName();
    } catch (e) {
        setLiveConnectionState('offline');
        const grid = document.getElementById('accounts-grid');
        if (grid && !accountsList.length) {
            grid.innerHTML = `<div class="no-data">Error loading accounts: ${escapeHtml(e.message)}</div>`;
        }
    }
};

function updateGlobalAccountName() {
    const nameEl = document.getElementById('currentAccountName');
    if (!nameEl) return;
    if (currentAccountId) {
        const acc = accountsList.find(a => a.id === currentAccountId);
        if (acc) {
            nameEl.textContent = acc.username;
            return;
        }
    }
    nameEl.textContent = accountsList.length ? 'Select an account' : 'No accounts online';
}

window.selectAccount = function (id) {
    currentAccountId = id;
    renderAccountGrid();
    const acc = accountsList.find(a => a.id === id);
    if (acc) {
        showToast(`Switched to ${acc.username}`, 'info');
        updateGlobalAccountName();
    }
    if (lineChart && lineChart.data && lineChart.data.datasets[0]) {
        lineChart.data.datasets[0].data = Array(30).fill(0);
        lineChart.update('none');
    }
    lastLogsHash = '';
    const configView = document.getElementById('config');
    if (configView && configView.classList.contains('active-view') && typeof loadConfig === 'function') {
        if (configMode === 'per_account') configAccountId = id;
        loadConfig();
    }
    if (typeof update === 'function') update(true);
    const dashNav = document.querySelector('.nav-item[data-view="dash"]');
    if (dashNav) nav('dash', dashNav);
};

function _createOnlineAccountCard(acc) {
    const card = document.createElement('div');
    card.className = 'account-picker-card';
    card.setAttribute('role', 'button');
    card.setAttribute('tabindex', '0');
    card.innerHTML = `
        <div class="account-card-top">
            <div class="account-avatar-slot"></div>
            <div class="account-card-meta">
                <div class="account-card-name"></div>
                <div class="account-card-id"></div>
                <div class="account-card-status"></div>
            </div>
            <span class="account-selected-badge" style="display:none;">Active</span>
        </div>
        <div class="account-card-stats">
            <div class="account-stat">
                <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/coins.svg');"></span>
                <div class="account-stat-val tabular-nums" data-stat="cash">0</div>
                <div class="account-stat-lbl">Balance</div>
            </div>
            <div class="account-stat">
                <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/terminal.svg');"></span>
                <div class="account-stat-val tabular-nums" data-stat="cmds">0</div>
                <div class="account-stat-lbl">Session Cmds</div>
            </div>
            <div class="account-stat">
                <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/bolt.svg');"></span>
                <div class="account-stat-val tabular-nums" data-stat="gems">0</div>
                <div class="account-stat-lbl">Gems Used</div>
            </div>
        </div>
        <div class="account-card-actions">
            <button type="button" class="btn-control gold btn-account-cash" data-act="check-balance">
                <span class="icon-svg" style="--icon: url('/static/assets/neura_icons/coins.svg');"></span>
                <span class="btn-text">Check Balance</span>
            </button>
        </div>
    `;
    card.dataset.accountId = acc.id;
    const cashBtn = card.querySelector('[data-act="check-balance"]');
    if (cashBtn) {
        cashBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            if (typeof window.checkAccountBalance === 'function') {
                window.checkAccountBalance(card.dataset.accountId, e.currentTarget);
            }
        });
    }
    card.addEventListener('click', () => window.selectAccount(card.dataset.accountId));
    card.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            window.selectAccount(card.dataset.accountId);
        }
    });
    return card;
}

function _updateOnlineAccountCard(card, acc) {
    card.dataset.accountId = acc.id;
    const isSelected = acc.id === currentAccountId;
    card.classList.toggle('selected', isSelected);

    const avatarSlot = card.querySelector('.account-avatar-slot');
    if (avatarSlot && avatarSlot.dataset.avatarUrl !== String(acc.avatar || '')) {
        avatarSlot.dataset.avatarUrl = String(acc.avatar || '');
        avatarSlot.innerHTML = acc.avatar
            ? `<img src="${escapeAttr(acc.avatar)}" class="account-avatar-lg" alt="">`
            : `<span class="icon-svg account-avatar-lg account-avatar-fallback" style="--icon: url('/static/assets/neura_icons/discord.svg');"></span>`;
    }

    const nameEl = card.querySelector('.account-card-name');
    if (nameEl && nameEl.textContent !== acc.username) nameEl.textContent = acc.username || 'Unknown';

    const idEl = card.querySelector('.account-card-id');
    const idText = `UID · ${acc.id}`;
    if (idEl && idEl.textContent !== idText) idEl.textContent = idText;

    const statusEl = card.querySelector('.account-card-status');
    if (statusEl) {
        const cls = acc.captcha_paused ? 'captcha' : (acc.paused ? 'paused' : 'running');
        const label = acc.captcha_paused ? 'Captcha' : (acc.paused ? 'Paused' : 'Running');
        statusEl.className = `account-card-status ${cls}`;
        if (statusEl.textContent !== label) statusEl.textContent = label;
    }

    const badge = card.querySelector('.account-selected-badge');
    if (badge) badge.style.display = isSelected ? 'inline-block' : 'none';

    const cashEl = card.querySelector('[data-stat="cash"]');
    const cashTxt = (Number(acc.cash) || 0).toLocaleString();
    if (cashEl && cashEl.textContent !== cashTxt) cashEl.textContent = cashTxt;

    const cmdsEl = card.querySelector('[data-stat="cmds"]');
    const cmdsTxt = String(acc.session_total || 0);
    if (cmdsEl && cmdsEl.textContent !== cmdsTxt) cmdsEl.textContent = cmdsTxt;

    const gemsEl = card.querySelector('[data-stat="gems"]');
    const gemsTxt = String(acc.gems_used || 0);
    if (gemsEl && gemsEl.textContent !== gemsTxt) gemsEl.textContent = gemsTxt;
}

function renderAccountGrid() {
    const grid = document.getElementById('accounts-grid');
    if (!grid) return;
    patchChildrenByKey(
        grid,
        accountsList,
        acc => acc.id,
        _createOnlineAccountCard,
        _updateOnlineAccountCard,
        '<div class="no-data">No accounts online yet. Start the bot to inspect live instances here.</div>'
    );
}

window.fetchAccountConfig = async function () {
    try {
        const res = await fetch('/api/accounts/config');
        if (!res.ok) return;
        const data = await res.json();
        accountConfigList = Array.isArray(data.accounts) ? data.accounts : [];
        renderAccountConfigList();
    } catch (e) {
        console.error('Failed to fetch account config');
    }
};

function renderAccountConfigList() {
    const el = document.getElementById('account-config-list');
    if (!el || isUserEditingIn(el)) return;
    patchChildrenByKey(
        el,
        accountConfigList,
        (acc, idx) => `${idx}-${acc.name || 'unnamed'}`,
        (_acc, i) => {
            const row = document.createElement('div');
            row.className = 'account-config-card';
            row.innerHTML = `
                <div class="account-config-info">
                    <strong class="acct-cfg-name"></strong>
                    <span class="mono acct-cfg-token"></span>
                    <span class="dim acct-cfg-meta"></span>
                </div>
                <div class="account-config-actions">
                    <button type="button" class="btn-proxy-sm" data-act="edit">Edit</button>
                    <button type="button" class="btn-proxy-sm danger" data-act="del">Remove</button>
                </div>
            `;
            row.querySelector('[data-act="edit"]').addEventListener('click', () => editAccountConfig(Number(row.dataset.index)));
            row.querySelector('[data-act="del"]').addEventListener('click', (e) => deleteAccountConfig(Number(row.dataset.index), e.currentTarget));
            return row;
        },
        (row, acc, i) => {
            row.dataset.index = String(i);
            row.querySelector('.acct-cfg-name').textContent = acc.name || 'Unnamed';
            row.querySelector('.acct-cfg-token').textContent = acc.token_masked || '••••••••';
            const proxy = acc.proxy_id ? `Proxy: ${acc.proxy_id}` : 'Direct';
            const status = acc.enabled !== false ? 'Enabled' : 'Disabled';
            const chCount = Array.isArray(acc.channels) ? acc.channels.length : 0;
            row.querySelector('.acct-cfg-meta').textContent = `${proxy} · ${chCount} channel(s) · ${status}`;
        },
        '<div class="no-data">No accounts saved yet. Click "Add Account" to configure one.</div>'
    );
}

window.showAccountForm = function (index = -1) {
    const modal = document.getElementById('account-form-modal');
    const title = document.getElementById('acct-form-title');
    const tokenInput = document.getElementById('acct-form-token');
    document.getElementById('acct-form-index').value = index;
    if (tokenInput) tokenInput.type = 'password';

    if (index >= 0 && accountConfigList[index]) {
        const acc = accountConfigList[index];
        title.textContent = 'Edit Account';
        document.getElementById('acct-form-name').value = acc.name || '';
        tokenInput.value = '';
        tokenInput.placeholder = acc.token_masked ? 'Leave blank to keep existing token' : 'Discord user token';
        document.getElementById('acct-form-channels').value = (acc.channels || []).join(' ');
        document.getElementById('acct-form-enabled').checked = acc.enabled !== false;
        if (typeof populateAccountProxyDropdown === 'function') populateAccountProxyDropdown();
        document.getElementById('acct-form-proxy').value = acc.proxy_id || '';
    } else {
        title.textContent = 'Add Account';
        document.getElementById('acct-form-name').value = '';
        tokenInput.value = '';
        tokenInput.placeholder = 'Discord user token';
        document.getElementById('acct-form-channels').value = '';
        document.getElementById('acct-form-enabled').checked = true;
        if (typeof populateAccountProxyDropdown === 'function') populateAccountProxyDropdown();
        document.getElementById('acct-form-proxy').value = '';
    }
    if (modal) modal.classList.add('visible');
};

window.hideAccountForm = function () {
    const modal = document.getElementById('account-form-modal');
    if (modal) modal.classList.remove('visible');
};

window.editAccountConfig = function (index) {
    showAccountForm(index);
};

window.deleteAccountConfig = async function (index, btn) {
    if (!confirm('Remove this account from config?')) return;
    await withButtonLock(btn, async () => {
        accountConfigList.splice(index, 1);
        await saveAccountConfigList();
    }, 'Removing...');
};

window.saveAccountForm = async function (btn) {
    const index = parseInt(document.getElementById('acct-form-index').value, 10);
    const name = document.getElementById('acct-form-name').value.trim();
    const token = document.getElementById('acct-form-token').value.trim();
    const channels = document.getElementById('acct-form-channels').value.trim().split(/\s+/).filter(Boolean);
    const proxy_id = document.getElementById('acct-form-proxy').value || null;
    const enabled = document.getElementById('acct-form-enabled').checked;

    if (!name) {
        showToast('Account name is required', 'error');
        return;
    }

    const entry = { name, channels, enabled, proxy_id };
    if (index >= 0 && accountConfigList[index]) {
        entry.token = token || accountConfigList[index].token;
        if (!entry.token) {
            showToast('Token is required', 'error');
            return;
        }
        accountConfigList[index] = entry;
    } else {
        if (!token) {
            showToast('Token is required for new accounts', 'error');
            return;
        }
        entry.token = token;
        accountConfigList.push(entry);
    }

    await withButtonLock(btn || document.getElementById('acct-save-btn'), async () => {
        const ok = await saveAccountConfigList();
        if (ok) hideAccountForm();
    }, 'Saving...');
};

async function saveAccountConfigList() {
    try {
        const res = await fetch('/api/accounts/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ accounts: accountConfigList }),
        });
        const data = await res.json();
        if (res.ok && data.status === 'success') {
            showToast('Accounts saved — restart bot to apply', 'success');
            await fetchAccountConfig();
            return true;
        }
        showToast(data.message || 'Failed to save accounts', 'error');
        return false;
    } catch (_e) {
        showToast('Request failed while saving accounts', 'error');
        return false;
    }
}
