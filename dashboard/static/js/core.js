/*
 * This file is part of NeuraSelf-UwU.
 * Copyright (c) 2025-Present Routo
 *
 * NeuraSelf-UwU is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 */

let currentConfig = {};
let originalConfig = null;
let globalConfigSnapshot = null;
let configOverridesMap = {};
let configMode = 'global'; // 'global' | 'per_account'
let configAccountId = null;
let configMetaAccounts = [];

let globalAnalyticsData = null;
let lineChart = null, sessChart = null, cashChart = null, pieChart = null, captchaChart = null;
let currentAccountId = null;
let accountsList = [];
let accountConfigList = [];
let activeConfigCategory = null;
let configSearchQuery = '';
let lastLogsHash = '';

const timeFormatter = new Intl.DateTimeFormat('en-US', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: true
});

const TOP_LEVEL_RESPONSE_KEYS = [
    'log_owo_responses',
    'owo_response_timeout_seconds',
    'max_response_retries',
    'stall_recovery_seconds'
];

const CONFIG_SECTION_ORDER = [
    'response_handling',
    'core',
    'multi_account',
    'stealth',
    'security',
    'webhook',
    'auto_vote',
    'reactionBot',
    'level_grind',
    'utilities',
    'gambling',
    'commands'
];

const CONFIG_CATEGORY_LABELS = {
    response_handling: 'Response & Recovery',
    core: 'Core Settings',
    multi_account: 'Multi-Account Wave',
    stealth: 'Stealth & Humanizer',
    security: 'Security & Captcha',
    webhook: 'Discord Webhook',
    auto_vote: 'AutoVote (Top.gg)',
    reactionBot: 'Reaction Bot',
    level_grind: 'Level Grind',
    utilities: 'Channel Utilities',
    gambling: 'Gambling Safeguards'
};

const CONFIG_CATEGORY_HINTS = {
    response_handling: 'OwO reply logging, response timeouts, retries, and stall watchdog',
    core: 'Command prefix, monitor bot ID, and account identity',
    multi_account: 'Wave launch batching and per-account send stagger timing',
    stealth: 'Typing simulation presets, custom speed curves, and human breaks',
    security: 'Captcha protection, notifications, and solver keys',
    webhook: 'Neura-Self Discord webhook URL, 6 event toggles, pet ranks, and captcha ping',
    auto_vote: 'Automated Top.gg voting schedule, proxy selection, and Turnstile keys',
    reactionBot: 'Automatic button/reaction responses for OwO embeds',
    level_grind: 'Periodic conversational messages for XP leveling',
    utilities: 'Automatic channel rotation and cooldowns',
    gambling: 'Global bankroll bounds, bet strategy, and max wager cap'
};

const CONFIG_CMD_HINTS = {
    owo: 'OwO command interval',
    hunt: 'Automatic hunting and shortform toggle',
    battle: 'Automatic battle and shortform toggle',
    curse: 'Curse command targets and schedule',
    pray: 'Pray command targets and schedule',
    cookie: 'Daily cookie recipient ID',
    daily: 'Automatic daily claim',
    check_balance: 'Periodic Cowoncy sync (owo cash) and startup check',
    coinflip: 'Coinflip wager, side, and shortform',
    slots: 'Slots wager amount',
    blackjack: 'Blackjack wager and shortform',
    sell_sac: 'Periodic pet selling and sacrificing',
    gems: 'Gem auto-equip tiers, types, and ordering',
    giveaway: 'Giveaway channel listener and join delay',
    huntbot: 'Huntbot automation and trait upgrade priorities',
    open: 'Auto-open crates and lootboxes',
    quest: 'Quest tracking, auto-claim, and alt coordination',
    rpp: 'Run / Pup / Piku routine commands',
    shop: 'Automatic ring purchasing',
    boss: 'Boss join chance, guild filters, and all-in settings'
};

function escapeHtml(val) {
    return String(val ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function escapeAttr(val) {
    return escapeHtml(val);
}

function showToast(message, type = 'success') {
    const stack = document.getElementById('neura-toast-stack');
    if (stack) {
        while (stack.children.length >= 4) {
            stack.removeChild(stack.firstElementChild);
        }
        const item = document.createElement('div');
        item.className = `neura-toast-item ${type}`;
        item.textContent = message;
        stack.appendChild(item);
        setTimeout(() => {
            if (item.parentNode === stack) {
                item.classList.add('is-leaving');
                setTimeout(() => item.remove(), 240);
            }
        }, 3200);
        return;
    }
    const toast = document.getElementById('neura-toast');
    const msgEl = document.getElementById('toast-message');
    if (!toast || !msgEl) return;
    msgEl.textContent = message;
    toast.className = `neura-toast show ${type}`;
    setTimeout(() => { toast.classList.remove('show'); }, 3000);
}

async function withButtonLock(btn, asyncFn, loadingLabel = null) {
    if (!btn) return asyncFn();
    if (btn.dataset.busy === '1') return;
    btn.dataset.busy = '1';
    const prevDisabled = btn.disabled;
    const textSpan = btn.querySelector('.btn-text');
    const prevText = textSpan ? textSpan.textContent : btn.textContent;
    btn.disabled = true;
    btn.classList.add('is-loading');
    if (loadingLabel) {
        if (textSpan) textSpan.textContent = loadingLabel;
        else btn.textContent = loadingLabel;
    }
    try {
        return await asyncFn();
    } finally {
        btn.dataset.busy = '0';
        btn.disabled = prevDisabled;
        btn.classList.remove('is-loading');
        if (loadingLabel) {
            if (textSpan) textSpan.textContent = prevText;
            else btn.textContent = prevText;
        }
    }
}

window.toggleInputVisibility = function (inputId, btn) {
    const input = document.getElementById(inputId);
    if (!input) return;
    const isHidden = input.type === 'password';
    input.type = isHidden ? 'text' : 'password';
    if (btn) {
        const lbl = btn.querySelector('.eye-label');
        if (lbl) lbl.textContent = isHidden ? 'Hide' : 'Show';
        else btn.textContent = isHidden ? 'Hide' : 'Show';
    }
};

function isUserEditingIn(container) {
    if (!container) return false;
    const active = document.activeElement;
    if (!active) return false;
    if (container.contains(active) && ['INPUT', 'TEXTAREA', 'SELECT'].includes(active.tagName)) {
        return true;
    }
    return Boolean(document.querySelector('.proxy-modal.visible'));
}

function patchChildrenByKey(container, items, getKey, createNode, updateNode, emptyHtml) {
    if (!container) return;
    if (!items || items.length === 0) {
        if (container.dataset.emptyRendered !== '1') {
            container.innerHTML = emptyHtml || '';
            container.dataset.emptyRendered = '1';
        }
        return;
    }
    if (container.dataset.emptyRendered === '1') {
        container.innerHTML = '';
        container.dataset.emptyRendered = '0';
    }

    const existingMap = new Map();
    Array.from(container.children).forEach(child => {
        const k = child.dataset && child.dataset.key;
        if (k) existingMap.set(k, child);
        else child.remove();
    });

    const desiredKeys = new Set();
    items.forEach((item, index) => {
        const key = String(getKey(item, index));
        desiredKeys.add(key);
        let node = existingMap.get(key);
        if (!node) {
            node = createNode(item, index);
            node.dataset.key = key;
        }
        updateNode(node, item, index);

        const currentAtIndex = container.children[index];
        if (currentAtIndex !== node) {
            container.insertBefore(node, currentAtIndex || null);
        }
    });

    existingMap.forEach((node, key) => {
        if (!desiredKeys.has(key)) node.remove();
    });
}

function setLiveConnectionState(mode) {
    const pill = document.getElementById('live-conn-pill');
    const txt = document.getElementById('live-conn-text');
    if (!pill || !txt) return;
    pill.classList.remove('paused', 'offline');
    if (mode === 'paused') {
        pill.classList.add('paused');
        txt.textContent = 'Paused';
    } else if (mode === 'offline') {
        pill.classList.add('offline');
        txt.textContent = 'Reconnecting';
    } else {
        txt.textContent = 'Live';
    }
}

function updateFleetHealthBar(accounts) {
    const list = Array.isArray(accounts) ? accounts : [];
    const total = list.length;
    const paused = list.filter(a => a.paused || a.captcha_paused).length;
    const active = Math.max(0, total - paused);
    const totalCash = list.reduce((acc, a) => acc + (Number(a.cash) || 0), 0);

    const setTxt = (id, val) => {
        const el = document.getElementById(id);
        if (el && el.textContent !== String(val)) el.textContent = String(val);
    };
    setTxt('fleet-total', total);
    setTxt('fleet-active', active);
    setTxt('fleet-paused', paused);
    setTxt('fleet-cowoncy', totalCash.toLocaleString());
}

function checkDirty() {
    const bar = document.getElementById('floating-save-bar');
    if (!bar) return;
    const configView = document.getElementById('config');
    const isConfigActive = configView && configView.classList.contains('active-view');
    const isDirty = originalConfig !== null && JSON.stringify(currentConfig) !== JSON.stringify(originalConfig);

    const labelEl = document.getElementById('floating-save-text');
    if (labelEl) {
        if (configMode === 'per_account' && configAccountId) {
            const acc = configMetaAccounts.find(a => a.id === configAccountId);
            labelEl.textContent = `Unsaved changes for ${acc ? acc.username : configAccountId}`;
        } else {
            labelEl.textContent = 'Unsaved changes to Global Settings';
        }
    }

    const applyAllBtn = document.getElementById('floating-save-all-btn');
    if (applyAllBtn) {
        applyAllBtn.style.display = configMode === 'per_account' ? 'inline-flex' : 'none';
    }

    if (isDirty && isConfigActive) {
        bar.classList.add('visible');
    } else {
        bar.classList.remove('visible');
    }
}

window.discardChanges = function () {
    if (!originalConfig) return;
    currentConfig = JSON.parse(JSON.stringify(originalConfig));
    if (typeof renderSettings === 'function') renderSettings(currentConfig);
    checkDirty();
    showToast('Unsaved changes discarded', 'info');
};

function setDeep(o, p, v) {
    if (!o || !p.length) return;
    if (p.length === 1) {
        o[p[0]] = v;
        return;
    }
    if (!o[p[0]] || typeof o[p[0]] !== 'object') o[p[0]] = {};
    setDeep(o[p[0]], p.slice(1), v);
}

function getDeep(o, p) {
    if (!o || !p || p.length === 0) return o;
    return getDeep(o[p[0]], p.slice(1));
}

function formatCfgLabel(key) {
    return String(key).replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
}

function cfgSearchBlob(path, label, categoryName, sections) {
    return [label, path, categoryName, ...(sections || [])].join(' ').toLowerCase();
}
