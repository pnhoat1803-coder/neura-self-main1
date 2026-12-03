/*
 * This file is part of NeuraSelf-UwU.
 * Copyright (c) 2025-Present Routo
 */

let proxyList = [];

window.fetchProxies = async function () {
    try {
        const res = await fetch('/api/proxies');
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        proxyList = Array.isArray(data.proxies) ? data.proxies : [];
        renderProxyStats();
        renderProxyTable();
        populateAccountProxyDropdown();
    } catch (e) {
        const el = document.getElementById('proxy-table-body');
        if (el && !proxyList.length) {
            el.innerHTML = '<tr><td colspan="7" class="no-data">Failed to load proxies</td></tr>';
        }
    }
};

function renderProxyStats() {
    const total = proxyList.length;
    const enabled = proxyList.filter(p => p.enabled !== false).length;
    const healthy = proxyList.filter(p => p.status === 'ok').length;
    const assigned = proxyList.filter(p => p.assigned_to).length;
    const free = proxyList.filter(p => p.enabled !== false && !p.assigned_to).length;

    const set = (id, val) => {
        const el = document.getElementById(id);
        if (el && el.textContent !== String(val)) el.textContent = String(val);
    };
    set('proxy-stat-total', total);
    set('proxy-stat-enabled', enabled);
    set('proxy-stat-healthy', healthy);
    set('proxy-stat-assigned', assigned);
    set('proxy-stat-free', free);
}

function statusBadgeHtml(status) {
    const cls = status === 'ok' ? 'proxy-status-ok' : (status === 'fail' ? 'proxy-status-fail' : 'proxy-status-unknown');
    const label = status === 'ok' ? 'OK' : (status === 'fail' ? 'FAIL' : 'UNKNOWN');
    return `<span class="proxy-status-badge ${cls}">${label}</span>`;
}

function renderProxyTable() {
    const body = document.getElementById('proxy-table-body');
    if (!body) return;

    patchChildrenByKey(
        body,
        proxyList,
        (p, idx) => p.id || `proxy-${idx}`,
        (p) => {
            const tr = document.createElement('tr');
            tr.innerHTML = `
                <td class="tabular-nums" data-col="idx"></td>
                <td data-col="label"></td>
                <td data-col="type"></td>
                <td class="mono" data-col="endpoint"></td>
                <td data-col="status"></td>
                <td data-col="assigned"></td>
                <td class="proxy-actions">
                    <button type="button" class="btn-proxy-sm" data-act="test">Test</button>
                    <button type="button" class="btn-proxy-sm danger" data-act="del">Del</button>
                </td>
            `;
            tr.querySelector('[data-act="test"]').addEventListener('click', (e) => testProxy(tr.dataset.proxyId, e.currentTarget));
            tr.querySelector('[data-act="del"]').addEventListener('click', (e) => deleteProxy(tr.dataset.proxyId, e.currentTarget));
            return tr;
        },
        (tr, p, i) => {
            tr.dataset.proxyId = String(p.id || '');
            tr.querySelector('[data-col="idx"]').textContent = String(i + 1);
            tr.querySelector('[data-col="label"]').textContent = p.label || '-';
            tr.querySelector('[data-col="type"]').textContent = p.type || 'socks5';
            tr.querySelector('[data-col="endpoint"]').textContent = `${p.host}:${p.port}`;
            tr.querySelector('[data-col="status"]').innerHTML = statusBadgeHtml(p.status || 'unknown');
            tr.querySelector('[data-col="assigned"]').textContent = p.assigned_to || '-';
        },
        '<tr><td colspan="7" class="no-data">No proxies configured yet. Use Bulk Import or Add Proxy above.</td></tr>'
    );
}

window.bulkImportProxies = async function (btn) {
    const textarea = document.getElementById('proxy-bulk-text');
    const resultEl = document.getElementById('proxy-bulk-result');
    if (!textarea) return;

    const text = textarea.value.trim();
    if (!text) {
        showToast('Paste at least one proxy line', 'warning');
        return;
    }

    await withButtonLock(btn, async () => {
        try {
            const res = await fetch('/api/proxies/bulk', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text }),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.message || 'Import failed');
            if (resultEl) {
                let msg = `Added ${data.added || 0} proxies.`;
                if (data.errors && data.errors.length) {
                    msg += ` ${data.errors.length} line(s) skipped.`;
                    const errLines = data.errors.slice(0, 5).map(e => `Line ${e.line}: ${escapeHtml(e.error)}`).join('<br>');
                    resultEl.innerHTML = `<div class="proxy-bulk-ok">${escapeHtml(msg)}</div><div class="proxy-bulk-err">${errLines}</div>`;
                } else {
                    resultEl.innerHTML = `<div class="proxy-bulk-ok">${escapeHtml(msg)}</div>`;
                }
            }
            textarea.value = '';
            proxyList = data.proxies || [];
            renderProxyStats();
            renderProxyTable();
            populateAccountProxyDropdown();
            showToast(`Imported ${data.added || 0} proxies`, 'success');
        } catch (e) {
            showToast(e.message || 'Bulk import failed', 'error');
        }
    }, 'Importing...');
};

window.testAllProxies = async function (btn) {
    await withButtonLock(btn, async () => {
        showToast('Testing all proxies...', 'info');
        try {
            const res = await fetch('/api/proxies/test', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: '{}'
            });
            const data = await res.json();
            proxyList = data.proxies || proxyList;
            renderProxyStats();
            renderProxyTable();
            const ok = (data.results || []).filter(r => r.ok).length;
            showToast(`Proxy check finished: ${ok} healthy`, 'success');
        } catch (_e) {
            showToast('Proxy test failed', 'error');
        }
    }, 'Testing...');
};

window.testProxy = async function (id, btn) {
    await withButtonLock(btn, async () => {
        try {
            const res = await fetch('/api/proxies/test', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ id }),
            });
            const data = await res.json();
            if (data.proxies) proxyList = data.proxies;
            else {
                const target = proxyList.find(p => p.id === id);
                if (target && data.status) target.status = data.status;
            }
            renderProxyStats();
            renderProxyTable();
            showToast(data.ok ? 'Proxy is healthy' : 'Proxy check failed', data.ok ? 'success' : 'error');
        } catch (_e) {
            showToast('Proxy test failed', 'error');
        }
    }, '...');
};

window.autoAssignProxies = async function (btn) {
    await withButtonLock(btn, async () => {
        try {
            const res = await fetch('/api/proxies/assign', { method: 'POST' });
            const data = await res.json();
            proxyList = data.proxies || proxyList;
            renderProxyStats();
            renderProxyTable();
            populateAccountProxyDropdown();
            if (typeof fetchAccountConfig === 'function') await fetchAccountConfig();
            showToast(`Assigned ${(data.assigned || []).length} proxies`, 'success');
        } catch (_e) {
            showToast('Auto-assign failed', 'error');
        }
    }, 'Assigning...');
};

window.deleteProxy = async function (id, btn) {
    if (!confirm('Remove this proxy? Accounts using it will switch to direct.')) return;
    await withButtonLock(btn, async () => {
        try {
            const res = await fetch(`/api/proxies/${encodeURIComponent(id)}`, { method: 'DELETE' });
            const data = await res.json();
            proxyList = data.proxies || [];
            renderProxyStats();
            renderProxyTable();
            populateAccountProxyDropdown();
            if (typeof fetchAccountConfig === 'function') await fetchAccountConfig();
            showToast('Proxy removed', 'info');
        } catch (_e) {
            showToast('Delete failed', 'error');
        }
    }, '...');
};

window.deleteAllProxies = async function (btn) {
    if (!confirm('Delete ALL proxies? This cannot be undone.')) return;
    await withButtonLock(btn, async () => {
        try {
            const res = await fetch('/api/proxies/all', { method: 'DELETE' });
            const data = await res.json();
            if (data.status === 'success') {
                proxyList = [];
                renderProxyStats();
                renderProxyTable();
                populateAccountProxyDropdown();
                if (typeof fetchAccountConfig === 'function') await fetchAccountConfig();
                showToast('All proxies deleted', 'info');
            } else {
                showToast('Failed to delete proxies', 'error');
            }
        } catch (_e) {
            showToast('Error deleting proxies', 'error');
        }
    }, 'Deleting...');
};

window.deleteFailedProxies = async function (btn) {
    if (!confirm('Delete all proxies with status "fail"?')) return;
    await withButtonLock(btn, async () => {
        try {
            const res = await fetch('/api/proxies/failed', { method: 'DELETE' });
            const data = await res.json();
            if (data.status === 'success') {
                proxyList = data.proxies || [];
                renderProxyStats();
                renderProxyTable();
                populateAccountProxyDropdown();
                if (typeof fetchAccountConfig === 'function') await fetchAccountConfig();
                showToast(`Deleted ${data.count || 0} failed proxies`, 'info');
            } else {
                showToast('Failed to delete failed proxies', 'error');
            }
        } catch (_e) {
            showToast('Error deleting failed proxies', 'error');
        }
    }, 'Cleaning...');
};

window.showAddProxyModal = function () {
    const modal = document.getElementById('proxy-add-modal');
    if (modal) modal.classList.add('visible');
};

window.hideAddProxyModal = function () {
    const modal = document.getElementById('proxy-add-modal');
    if (modal) modal.classList.remove('visible');
    const input = document.getElementById('proxy-add-line');
    if (input) input.value = '';
};

window.addSingleProxy = async function (btn) {
    const input = document.getElementById('proxy-add-line');
    if (!input || !input.value.trim()) {
        showToast('Enter a proxy endpoint first', 'warning');
        return;
    }

    await withButtonLock(btn, async () => {
        try {
            const res = await fetch('/api/proxies/bulk', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: input.value.trim() }),
            });
            const data = await res.json();
            proxyList = data.proxies || proxyList;
            renderProxyStats();
            renderProxyTable();
            populateAccountProxyDropdown();
            hideAddProxyModal();
            showToast('Proxy added', 'success');
        } catch (_e) {
            showToast('Failed to add proxy', 'error');
        }
    }, 'Adding...');
};

function populateAccountProxyDropdown() {
    const sel = document.getElementById('acct-form-proxy');
    if (!sel) return;
    const current = sel.value;
    sel.innerHTML = '<option value="">None (direct)</option>' +
        proxyList.filter(p => p.enabled !== false).map(p =>
            `<option value="${escapeAttr(p.id)}">${escapeHtml(p.label || `${p.host}:${p.port}`)} [${escapeHtml(p.type || 'socks5')}]</option>`
        ).join('');
    if (current) sel.value = current;
}
