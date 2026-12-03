/*
 * This file is part of NeuraSelf-UwU.
 * Copyright (c) 2025-Present Routo
 */

const _pollTimers = {
    accounts: null,
    stats: null,
    captchas: null
};

function startBackgroundPolling() {
    stopBackgroundPolling();
    if (document.hidden) {
        setLiveConnectionState('paused');
        return;
    }
    setLiveConnectionState('live');
    _pollTimers.accounts = setInterval(() => {
        if (!document.hidden && typeof window.fetchAccounts === 'function') {
            window.fetchAccounts();
        }
    }, 5000);
    _pollTimers.stats = setInterval(() => {
        if (!document.hidden && typeof window.update === 'function') {
            window.update(false);
        }
    }, 1500);
    _pollTimers.captchas = setInterval(() => {
        if (!document.hidden && typeof window.pollForCaptchas === 'function') {
            window.pollForCaptchas();
        }
    }, 2500);
}

function stopBackgroundPolling() {
    Object.keys(_pollTimers).forEach(k => {
        if (_pollTimers[k]) {
            clearInterval(_pollTimers[k]);
            _pollTimers[k] = null;
        }
    });
}

function initConfigSearch() {
    const input = document.getElementById('config-search');
    if (!input) return;
    input.addEventListener('input', () => {
        if (typeof filterConfigSearch === 'function') filterConfigSearch(input.value);
    });
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && typeof clearConfigSearch === 'function') clearConfigSearch();
    });
}

function updateMobileControls() {
    const mobileControls = document.getElementById('mobileControls');
    const dash = document.getElementById('dash');
    if (!mobileControls || !dash) return;
    const isDashboard = dash.classList.contains('active-view');
    mobileControls.style.display = (isDashboard && window.innerWidth <= 768) ? 'flex' : 'none';
}

document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
        stopBackgroundPolling();
        setLiveConnectionState('paused');
    } else {
        setLiveConnectionState('live');
        if (typeof window.fetchAccounts === 'function') window.fetchAccounts();
        if (typeof window.update === 'function') window.update(false);
        if (typeof window.pollForCaptchas === 'function') window.pollForCaptchas();
        startBackgroundPolling();
    }
});

document.addEventListener('DOMContentLoaded', () => {
    try {
        if (localStorage.getItem('neura_sidebar_collapsed') === '1') {
            const sb = document.getElementById('appSidebar');
            if (sb) sb.classList.add('collapsed');
        }
    } catch (_e) {}

    if (typeof initDashCharts === 'function') initDashCharts();
    if (typeof window.fetchAccounts === 'function') window.fetchAccounts();
    if (typeof window.fetchProxies === 'function') window.fetchProxies();
    if (typeof window.fetchAccountConfig === 'function') window.fetchAccountConfig();
    if (typeof window.loadConfig === 'function') window.loadConfig();
    if (typeof window.pollForCaptchas === 'function') window.pollForCaptchas();

    initConfigSearch();
    updateMobileControls();
    window.addEventListener('resize', updateMobileControls);
    startBackgroundPolling();

    setTimeout(() => {
        document.querySelectorAll('.view.view-entering').forEach(v => v.classList.remove('view-entering'));
    }, 560);
});
