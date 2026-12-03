/*
 * This file is part of NeuraSelf-UwU.
 * Copyright (c) 2025-Present Routo
 */

function initDashCharts() {
    try {
        const canvas = document.getElementById('lineChart');
        if (!canvas || typeof Chart === 'undefined') return;
        const c2 = canvas.getContext('2d');
        lineChart = new Chart(c2, {
            type: 'line',
            data: {
                labels: Array(30).fill(''),
                datasets: [{
                    data: Array(30).fill(0),
                    borderColor: '#F43F5E',
                    backgroundColor: 'rgba(225, 29, 72, 0.18)',
                    borderWidth: 2,
                    fill: true,
                    pointRadius: 2,
                    pointBackgroundColor: '#F43F5E',
                    pointHoverRadius: 5,
                    tension: 0.35
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                scales: {
                    x: { display: false },
                    y: {
                        min: 0,
                        suggestedMax: 10,
                        grid: { color: 'rgba(239, 68, 68, 0.1)' },
                        ticks: { color: '#A1A1AA', font: { size: 11 } }
                    }
                },
                plugins: { legend: { display: false } }
            }
        });
    } catch (_e) {}
}

let _statsFetching = false;
let _lastFleetConsoleHash = '';

window.update = async function (forceLogs = false, triggerBtn = null) {
    if (_statsFetching && !forceLogs) return;
    _statsFetching = true;

    const run = async () => {
        try {
            const q = currentAccountId ? `?id=${encodeURIComponent(currentAccountId)}` : '';
            const res = await fetch(`/api/stats${q}`);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const d = await res.json();
            setLiveConnectionState(document.hidden ? 'paused' : 'live');
            if (!d || Object.keys(d).length === 0) return;

            const setTxt = (id, val) => {
                const el = document.getElementById(id);
                const s = String(val ?? '');
                if (el && el.textContent !== s) el.textContent = s;
            };

            if (d.bot) {
                setTxt('currentAccountName', d.bot.username || 'Unknown');
            }
            if (d.uptime) setTxt('uptimeDisplay', d.uptime);

            // Unified Fleet-Wide KPIs
            const fleet = d.fleet || null;
            if (fleet) {
                const totalCash = Number(fleet.total_cash) || 0;
                const profit = Number(fleet.total_session_profit) || 0;
                const profitPrefix = profit >= 0 ? '+' : '';
                setTxt('cash', totalCash.toLocaleString());
                setTxt('fleetSessionProfit', `Session delta: ${profitPrefix}${profit.toLocaleString()}`);

                const activeCnt = Number(fleet.active_accounts) || 0;
                const totalCnt = Number(fleet.total_accounts) || 0;
                const pausedOnly = Math.max(0, (Number(fleet.paused_accounts) || 0) - (Number(fleet.captcha_accounts) || 0));
                const captchaCnt = Number(fleet.captcha_accounts) || 0;
                setTxt('fleetActiveNodes', `${activeCnt} / ${totalCnt}`);
                setTxt('fleetNodesFarming', `${activeCnt} Farming`);
                setTxt('fleetNodesPaused', `${pausedOnly} Paused`);
                setTxt('fleetNodesCaptcha', `${captchaCnt} Captcha`);

                const totalCycles = (Number(fleet.total_hunts) || 0) + (Number(fleet.total_battles) || 0) + (Number(fleet.total_owos) || 0);
                setTxt('fleetTotalCycles', totalCycles.toLocaleString());
                setTxt('huntsTodayVal', (Number(fleet.total_hunts) || 0).toLocaleString());
                setTxt('battlesTodayVal', (Number(fleet.total_battles) || 0).toLocaleString());
                setTxt('totalOwOVal', (Number(fleet.total_owos) || 0).toLocaleString());
                setTxt('cpm', fleet.fleet_cpm ?? 0);

                setTxt('fleetQuestsDone', `${Number(fleet.total_quests_done) || 0} / ${Number(fleet.total_quests) || 0}`);
                setTxt(
                    'fleetCaptchaAlerts',
                    `${Number(fleet.total_captchas) || 0} Captchas Solved · ${Number(fleet.total_warnings) || 0} Alerts`
                );

                if (lineChart && lineChart.data && lineChart.data.datasets[0]) {
                    lineChart.data.datasets[0].data.push(Number(fleet.fleet_cpm) || 0);
                    lineChart.data.datasets[0].data.shift();
                    lineChart.update('none');
                }
            } else {
                setTxt('cash', (Number(d.cash) || 0).toLocaleString());
                if (d.chart_data) {
                    setTxt('huntsTodayVal', (d.chart_data.hunt || 0).toLocaleString());
                    setTxt('battlesTodayVal', (d.chart_data.battle || 0).toLocaleString());
                    setTxt('cpm', d.chart_data.perf_bpm ?? 0);
                    setTxt('totalOwOVal', (d.chart_data.owo || 0).toLocaleString());
                    if (lineChart && lineChart.data && lineChart.data.datasets[0]) {
                        lineChart.data.datasets[0].data.push(d.chart_data.perf_bpm || 0);
                        lineChart.data.datasets[0].data.shift();
                        lineChart.update('none');
                    }
                }
            }

            if (Array.isArray(d.accounts)) {
                renderFleetMatrix(d.accounts);
            }
            if (Array.isArray(d.fleet_logs)) {
                renderFleetConsole(d.fleet_logs, forceLogs);
            }
            if (d.logs) renderLogs(d.logs, forceLogs);

            const dot = document.getElementById('statusDot');
            const lbl = document.getElementById('botStatus');
            const overallStatus = fleet
                ? (fleet.active_accounts > 0 ? 'ONLINE' : (fleet.total_accounts > 0 ? 'PAUSED' : 'STANDBY'))
                : d.status;
            if (lbl && overallStatus) lbl.textContent = overallStatus;
            if (dot) {
                dot.className = 'ping-dot' + (overallStatus === 'PAUSED' ? ' paused' : (overallStatus === 'OFFLINE' || overallStatus === 'STANDBY' ? ' offline' : ''));
            }

            const secAlert = document.getElementById('securityAlert');
            const captchaMsg = document.getElementById('captchaMsg');
            if (secAlert && captchaMsg) {
                if (d.status === 'PAUSED' && d.security && d.security.last_message) {
                    secAlert.style.display = 'flex';
                    if (captchaMsg.textContent !== d.security.last_message) {
                        captchaMsg.textContent = d.security.last_message;
                    }
                } else {
                    secAlert.style.display = 'none';
                }
            }

            if (d.security) {
                setTxt('sec-captchas', d.security.captchas ?? 0);
                setTxt('sec-bans', d.security.bans ?? 0);
                setTxt('sec-warns', d.security.warnings ?? 0);
            }

            renderQuests(d.quest_data, d.next_quest_timer);
            if (d.cmd_states) renderScheduler(d.cmd_states);
            if (typeof fetchSecuritySummary === 'function') fetchSecuritySummary();
        } catch (_e) {
            setLiveConnectionState('offline');
        } finally {
            _statsFetching = false;
        }
    };

    if (triggerBtn) {
        await withButtonLock(triggerBtn, run, 'Refreshing...');
    } else {
        await run();
    }
};

function renderFleetMatrix(accounts) {
    const tbody = document.getElementById('fleetMatrixBody');
    const countBadge = document.getElementById('fleetMatrixCount');
    const list = Array.isArray(accounts) ? accounts : [];
    if (countBadge) {
        const txt = `${list.length} Account${list.length === 1 ? '' : 's'}`;
        if (countBadge.textContent !== txt) countBadge.textContent = txt;
    }
    if (!tbody) return;

    patchChildrenByKey(
        tbody,
        list,
        acc => acc.id,
        (acc) => {
            const tr = document.createElement('tr');
            tr.className = 'fleet-matrix-row';
            tr.innerHTML = `
                <td>
                    <div class="fm-acct-cell">
                        <span class="fm-acct-name"></span>
                        <span class="fm-acct-uid mono"></span>
                    </div>
                </td>
                <td><span class="fm-status-badge"></span></td>
                <td class="mono tabular-nums">
                    <div class="fm-cash-val">0</div>
                    <div class="fm-profit-val"></div>
                </td>
                <td class="mono tabular-nums fm-hbo-cell">0 / 0 / 0</td>
                <td class="fm-gems-quests">
                    <div class="fm-gems-val"></div>
                    <div class="fm-quests-val"></div>
                </td>
                <td class="mono tabular-nums fm-uptime-cell">00:00:00</td>
                <td class="col-actions">
                    <div class="fm-row-actions">
                        <button type="button" class="btn-proxy-sm fm-btn-cash" data-act="cash" title="Check Cowoncy balance">Check Balance</button>
                        <button type="button" class="btn-proxy-sm fm-btn-toggle" data-act="toggle">Pause</button>
                    </div>
                </td>
            `;
            tr.dataset.accountId = acc.id;
            tr.querySelector('[data-act="cash"]').addEventListener('click', (e) => {
                e.stopPropagation();
                window.checkAccountBalance(tr.dataset.accountId, e.currentTarget);
            });
            tr.querySelector('[data-act="toggle"]').addEventListener('click', (e) => {
                e.stopPropagation();
                const isPaused = tr.dataset.paused === '1';
                window.toggleAccountRun(tr.dataset.accountId, isPaused, e.currentTarget);
            });
            return tr;
        },
        (tr, acc) => {
            tr.dataset.accountId = acc.id;
            tr.dataset.paused = acc.paused ? '1' : '0';
            tr.classList.toggle('is-selected', acc.id === currentAccountId);

            const nameEl = tr.querySelector('.fm-acct-name');
            if (nameEl.textContent !== acc.username) nameEl.textContent = acc.username || 'Unknown';
            const uidEl = tr.querySelector('.fm-acct-uid');
            const uidTxt = `ID ${acc.id}`;
            if (uidEl.textContent !== uidTxt) uidEl.textContent = uidTxt;

            const badge = tr.querySelector('.fm-status-badge');
            const stLower = String(acc.status || 'Offline').toLowerCase();
            badge.className = `fm-status-badge status-${stLower}`;
            if (badge.textContent !== acc.status) badge.textContent = acc.status || 'Offline';

            const cashEl = tr.querySelector('.fm-cash-val');
            const cashTxt = (Number(acc.cash) || 0).toLocaleString();
            if (cashEl.textContent !== cashTxt) cashEl.textContent = cashTxt;

            const profit = Number(acc.profit) || 0;
            const profitEl = tr.querySelector('.fm-profit-val');
            const pTxt = profit === 0 ? '±0' : `${profit > 0 ? '+' : ''}${profit.toLocaleString()}`;
            profitEl.className = `fm-profit-val ${profit > 0 ? 'pos' : (profit < 0 ? 'neg' : '')}`;
            if (profitEl.textContent !== pTxt) profitEl.textContent = pTxt;

            const hboEl = tr.querySelector('.fm-hbo-cell');
            const hboTxt = `${Number(acc.hunts) || 0} / ${Number(acc.battles) || 0} / ${Number(acc.owos) || 0}`;
            if (hboEl.textContent !== hboTxt) hboEl.textContent = hboTxt;

            const gemsEl = tr.querySelector('.fm-gems-val');
            const gemsTxt = `Gems: ${acc.gems_status || 'Ready'}`;
            if (gemsEl.textContent !== gemsTxt) gemsEl.textContent = gemsTxt;

            const qEl = tr.querySelector('.fm-quests-val');
            const qTxt = `Quests: ${acc.quest_summary || '0/0'}`;
            if (qEl.textContent !== qTxt) qEl.textContent = qTxt;

            const upEl = tr.querySelector('.fm-uptime-cell');
            if (upEl.textContent !== (acc.uptime || '00:00:00')) upEl.textContent = acc.uptime || '00:00:00';

            const toggleBtn = tr.querySelector('[data-act="toggle"]');
            const nextLabel = acc.paused ? 'Start' : 'Pause';
            toggleBtn.classList.toggle('danger', !acc.paused);
            if (toggleBtn.dataset.busy !== '1' && toggleBtn.textContent !== nextLabel) {
                toggleBtn.textContent = nextLabel;
            }
        },
        '<tr><td colspan="7" class="empty-state-inline">No accounts online yet.</td></tr>'
    );
}

function renderFleetConsole(logs, force = false) {
    const box = document.getElementById('fleetLiveConsole');
    if (!box) return;
    const list = Array.isArray(logs) ? logs.slice(0, 80) : [];
    const hash = `${list.length}|${list.slice(0, 5).map(l => `${l.timestamp}:${l.bot_name}:${l.message}`).join('|')}`;
    if (!force && hash === _lastFleetConsoleHash) return;
    _lastFleetConsoleHash = hash;

    if (!list.length) {
        box.innerHTML = '<div class="empty-state-inline">No fleet activity recorded yet.</div>';
        return;
    }

    box.innerHTML = list.map(l => {
        const typeStr = String(l.type || 'INFO');
        const tagClass = `tag-${typeStr.toLowerCase()}`;
        const localTime = l.timestamp ? timeFormatter.format(new Date(l.timestamp * 1000)) : (l.time || '');
        const botTag = l.bot_name
            ? `<span class="fc-acct-pill">${escapeHtml(l.bot_name)}</span>`
            : '<span class="fc-acct-pill">Fleet</span>';
        return `<div class="history-item ${escapeAttr(typeStr.toLowerCase())}">${botTag}<span class="history-time">[${escapeHtml(localTime)}]</span> <span class="history-tag ${escapeAttr(tagClass)}">${escapeHtml(typeStr)}</span> <span class="history-msg">${escapeHtml(l.message || '')}</span></div>`;
    }).join('');
}

window.toggleAccountRun = async function (accountId, currentlyPaused, el) {
    const act = currentlyPaused ? 'start' : 'stop';
    await withButtonLock(el, async () => {
        try {
            const res = await fetch(`/api/accounts/${encodeURIComponent(accountId)}/action`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: act })
            });
            const data = await res.json();
            if (!res.ok || data.success === false) {
                showToast(data.error || `Failed to ${act} account`, 'error');
                return;
            }
            showToast(act === 'start' ? 'Account resumed' : 'Account paused', act === 'stop' ? 'warning' : 'success');
            await window.refreshDashboard();
        } catch (_e) {
            showToast('Account toggle request failed', 'error');
        }
    }, act === 'start' ? 'Starting...' : 'Pausing...');
};

function renderScheduler(states) {
    const list = document.getElementById('schedulerList');
    if (!list) return;
    const now = Date.now() / 1000;
    const items = Object.entries(states || {}).map(([id, s]) => {
        if (!s || typeof s !== 'object') return null;
        const lastRan = Number(s.last_ran) || 0;
        const delay = Math.max(1, Number(s.delay) || 1);
        const remaining = Math.max(0, lastRan + delay - now);
        return { id, priority: s.priority || 3, delay, in_queue: Boolean(s.in_queue), remaining };
    }).filter(Boolean);

    items.sort((a, b) => a.remaining - b.remaining);

    patchChildrenByKey(
        list,
        items,
        item => item.id,
        (item) => {
            const el = document.createElement('div');
            el.className = 'sched-item';
            el.innerHTML = `
                <div class="sched-item-top">
                    <div class="sched-item-name">
                        <span class="sched-dot"></span>
                        <span class="sched-label"></span>
                    </div>
                    <span class="sched-status"></span>
                </div>
                <div class="sched-bar-track">
                    <div class="sched-bar-fill"></div>
                </div>
            `;
            return el;
        },
        (el, item) => {
            const dot = el.querySelector('.sched-dot');
            dot.classList.toggle('priority', item.priority <= 2);
            const lbl = el.querySelector('.sched-label');
            const name = item.id.toUpperCase();
            if (lbl.textContent !== name) lbl.textContent = name;

            const statusEl = el.querySelector('.sched-status');
            const fillEl = el.querySelector('.sched-bar-fill');
            let progress = 0;
            if (item.in_queue) {
                if (statusEl.className !== 'sched-status sched-status-queued') {
                    statusEl.className = 'sched-status sched-status-queued';
                    statusEl.innerHTML = '<span class="icon-svg" style="--icon: url(\'/static/assets/neura_icons/sync.svg\'); width:13px; height:13px; animation: spin 2s linear infinite;"></span> QUEUED';
                }
                progress = 100;
            } else {
                const displayTime = Math.ceil(item.remaining);
                const timeStr = displayTime > 60 ? `${Math.floor(displayTime / 60)}m ${displayTime % 60}s` : `${displayTime}s`;
                const txt = `in ${timeStr}`;
                statusEl.className = 'sched-status sched-status-time';
                if (statusEl.textContent !== txt) statusEl.textContent = txt;
                progress = Math.min(100, Math.max(0, 100 - (item.remaining / item.delay) * 100));
            }
            fillEl.classList.toggle('queued', item.in_queue);
            fillEl.style.width = `${progress.toFixed(1)}%`;
        },
        '<div class="empty-state-inline">No scheduled actions yet.</div>'
    );
}

function renderQuests(quests, timer) {
    const list = document.getElementById('questList');
    const timerEl = document.getElementById('nextQuestTimer');
    if (!list || !timerEl) return;

    if (timer) {
        timerEl.style.display = 'inline-flex';
        const txt = `Next quest: ${timer}`;
        if (timerEl.dataset.timerText !== txt) {
            timerEl.dataset.timerText = txt;
            timerEl.innerHTML = `<span class="icon-svg" style="--icon: url('/static/assets/neura_icons/clock.svg'); width:14px; height:14px;"></span> ${escapeHtml(txt)}`;
        }
    } else {
        timerEl.style.display = 'none';
    }

    const qList = Array.isArray(quests) ? quests : [];
    patchChildrenByKey(
        list,
        qList,
        (q, idx) => `${idx}-${q.description || 'quest'}`,
        () => {
            const card = document.createElement('div');
            card.className = 'quest-card';
            card.innerHTML = `
                <div class="quest-card-top">
                    <span class="quest-desc"></span>
                    <span class="quest-count"></span>
                </div>
                <div class="quest-meta"></div>
                <div class="quest-progress-track">
                    <div class="quest-progress-fill"></div>
                </div>
            `;
            return card;
        },
        (card, q) => {
            const total = Math.max(1, Number(q.total) || 1);
            const current = Number(q.current) || 0;
            const percent = Math.min(100, Math.round((current / total) * 100));
            const isCompleted = Boolean(q.completed);
            const color = isCompleted ? 'var(--success)' : 'var(--primary)';

            let status = 'Auto-solving';
            if (isCompleted) status = 'Completed';
            else {
                const desc = String(q.description || '').toLowerCase();
                const socialQuests = ['friend', 'pray to you', 'curse you', 'cookie from', 'action command on you', 'emote command on you'];
                if (socialQuests.some(s => desc.includes(s))) status = 'Alt Coordinated';
                else if (desc.includes('hunt 3 animals')) status = 'Gem Optimized';
                else if (desc.includes('gamble')) status = 'Auto Gambling';
            }

            const descEl = card.querySelector('.quest-desc');
            if (descEl.textContent !== q.description) descEl.textContent = q.description || 'Quest';
            const cntEl = card.querySelector('.quest-count');
            const cntTxt = `${current}/${total}`;
            if (cntEl.textContent !== cntTxt) cntEl.textContent = cntTxt;
            cntEl.style.color = color;

            const metaEl = card.querySelector('.quest-meta');
            if (metaEl.textContent !== status) metaEl.textContent = status;
            metaEl.style.color = isCompleted ? 'var(--success)' : 'var(--text-muted)';

            const fillEl = card.querySelector('.quest-progress-fill');
            fillEl.style.width = `${percent}%`;
            fillEl.style.background = color;
        },
        '<div class="empty-state-inline">No active quests tracked. Run "o quest" to sync with OwO.</div>'
    );
}

function renderLogs(logs, force = false) {
    const t = document.getElementById('term');
    if (!t) return;
    const list = Array.isArray(logs) ? logs : [];
    const currentHash = `${list.length}|${list.slice(0, 5).map(l => `${l.timestamp}:${l.message}`).join('|')}`;
    if (!force && currentHash === lastLogsHash) return;
    lastLogsHash = currentHash;

    if (!list.length) {
        t.innerHTML = '<div class="empty-state-inline">No log events recorded yet.</div>';
        return;
    }

    t.innerHTML = list.map(l => {
        const typeStr = String(l.type || 'INFO');
        const tagClass = `tag-${typeStr.toLowerCase()}`;
        const localTime = l.timestamp ? timeFormatter.format(new Date(l.timestamp * 1000)) : (l.time || '');
        const botTag = l.bot_name ? `<span style="color:#FB7185; margin-right:6px;">[${escapeHtml(l.bot_name)}]</span>` : '';
        return `<div class="history-item ${escapeAttr(typeStr.toLowerCase())}">${botTag}<span class="history-time">[${escapeHtml(localTime)}]</span> <span class="history-tag ${escapeAttr(tagClass)}">${escapeHtml(typeStr)}</span> <span class="history-msg">${escapeHtml(l.message || '')}</span></div>`;
    }).join('');
}

window.resumeBot = async function (el) {
    await withButtonLock(el, async () => {
        try {
            const res = await fetch('/api/security', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'resume', id: currentAccountId })
            });
            const data = await res.json();
            if (!res.ok || data.success === false) {
                showToast(data.error || 'Failed to resume account', 'error');
                return;
            }
            const alertBox = document.getElementById('securityAlert');
            if (alertBox) alertBox.style.display = 'none';
            showToast('Account resumed from security pause', 'success');
            await update(false);
        } catch (_e) {
            showToast('Request failed while resuming', 'error');
        }
    }, 'Resuming...');
};

window.refreshDashboard = async function () {
    await window.update(false);
    if (typeof window.fetchAccounts === 'function') {
        await window.fetchAccounts();
    }
};

window.checkAccountBalance = async function (accountId, el) {
    const uid = accountId || currentAccountId;
    if (!uid) {
        showToast('No account selected', 'error');
        return;
    }
    await withButtonLock(el, async () => {
        try {
            showToast('Checking Cowoncy balance...', 'info');
            const res = await fetch(`/api/accounts/${encodeURIComponent(uid)}/action`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'cash' })
            });
            const data = await res.json();
            if (!res.ok || data.success === false) {
                showToast(data.error || 'Failed to check balance', 'error');
                return;
            }
            setTimeout(() => {
                window.refreshDashboard();
            }, 2500);
        } catch (_e) {
            showToast('Balance check request failed', 'error');
        }
    }, 'Checking...');
};

window.action = async function (a, el) {
    if (a === 'cash' || a === 'checkcash') {
        return window.checkAccountBalance(currentAccountId, el);
    }
    const labels = { start: 'Starting...', stop: 'Stopping...', cash: 'Checking...' };
    await withButtonLock(el, async () => {
        try {
            const res = await fetch('/api/control', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: a, id: currentAccountId })
            });
            const data = await res.json();
            if (!res.ok || data.success === false) {
                showToast(data.error || `Action "${a}" failed`, 'error');
                return;
            }
            const msg = a === 'start' ? 'Account started' : (a === 'stop' ? 'Account paused' : 'Cash check command sent');
            showToast(msg, a === 'stop' ? 'warning' : 'success');
            await update(false);
            if (typeof window.fetchAccounts === 'function') window.fetchAccounts();
        } catch (_e) {
            showToast('Control request failed', 'error');
        }
    }, labels[a] || null);
};

window.fleetAction = async function (a, el) {
    const labels = { start: 'Starting All...', stop: 'Pausing All...', cash: 'Syncing Cash...' };
    await withButtonLock(el, async () => {
        try {
            const endpoint = a === 'cash' ? '/api/fleet/sync-cash' : '/api/control';
            const body = a === 'cash' ? {} : { action: a, id: 'all' };
            if (a === 'cash') {
                showToast('Checking Cowoncy balance...', 'info');
            }
            const res = await fetch(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body)
            });
            const data = await res.json();
            if (!res.ok || data.success === false) {
                showToast(data.error || `Fleet action "${a}" failed`, 'error');
                return;
            }
            const count = Number(data.affected || 0);
            const locked = Number(data.captcha_locked || 0);
            let msg = a === 'start'
                ? `Started ${count} account(s)`
                : (a === 'stop' ? `Paused ${count} account(s)` : `Cash sync queued for ${count} account(s)`);
            if (locked > 0) msg += ` (${locked} captcha-locked)`;
            showToast(msg, a === 'stop' ? 'warning' : 'success');
            if (a === 'cash') {
                setTimeout(() => {
                    window.refreshDashboard();
                }, 2500);
            } else {
                if (typeof window.fetchAccounts === 'function') await window.fetchAccounts();
                await update(false);
            }
        } catch (_e) {
            showToast('Fleet control request failed', 'error');
        }
    }, labels[a] || null);
};
