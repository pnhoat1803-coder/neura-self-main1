/*
 * This file is part of NeuraSelf-UwU.
 * Copyright (c) 2025-Present Routo
 */

let _viewEnterTimer = null;

window.nav = function (id, el) {
    document.querySelectorAll('.view').forEach(v => {
        v.classList.remove('active-view', 'view-entering');
    });
    document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));

    const target = document.getElementById(id);
    if (!target) return;

    target.classList.add('active-view', 'view-entering');
    if (_viewEnterTimer) clearTimeout(_viewEnterTimer);
    _viewEnterTimer = setTimeout(() => {
        target.classList.remove('view-entering');
    }, 560);

    if (el) {
        el.classList.add('active');
    } else {
        const matched = document.querySelector(`.nav-item[data-view="${id}"]`);
        if (matched) matched.classList.add('active');
    }

    checkDirty();

    const mobileControls = document.getElementById('mobileControls');
    if (mobileControls) {
        mobileControls.style.display = (id === 'dash' && window.innerWidth <= 768) ? 'flex' : 'none';
    }

    if (window.innerWidth <= 768) {
        const sidebar = document.querySelector('.sidebar');
        if (sidebar && sidebar.classList.contains('active')) {
            toggleMobileMenu();
        }
    }

    if (id === 'accounts') {
        if (typeof renderAccountGrid === 'function') renderAccountGrid();
        if (typeof fetchAccountConfig === 'function') fetchAccountConfig();
        if (typeof fetchProxies === 'function') fetchProxies();
    } else if (id === 'dash' || id === 'logs') {
        if (typeof update === 'function') update(id === 'logs');
    } else if (id === 'proxies' && typeof fetchProxies === 'function') {
        fetchProxies();
    } else if (id === 'config' && typeof loadConfig === 'function') {
        loadConfig();
    } else if (id === 'history' && typeof loadHistory === 'function') {
        loadHistory();
    } else if (id === 'security') {
        if (typeof fetchSecuritySummary === 'function') fetchSecuritySummary();
        if (typeof pollForCaptchas === 'function') pollForCaptchas();
    }
};

window.toggleMobileMenu = function () {
    const s = document.querySelector('.sidebar');
    const o = document.querySelector('.sidebar-overlay');
    const t = document.querySelector('.mobile-menu-toggle');
    if (!s || !o || !t) return;
    s.classList.toggle('active');
    o.classList.toggle('active');
    t.classList.toggle('active');
    document.body.style.overflow = s.classList.contains('active') ? 'hidden' : '';
};

window.toggleSidebarCollapse = function () {
    const sidebar = document.getElementById('appSidebar');
    if (!sidebar) return;
    const collapsed = sidebar.classList.toggle('collapsed');
    try {
        localStorage.setItem('neura_sidebar_collapsed', collapsed ? '1' : '0');
    } catch (_e) {}
};
