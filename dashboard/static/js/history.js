/*
 * This file is part of NeuraSelf-UwU.
 * Copyright (c) 2025-Present Routo
 */

window.loadHistory = async function (btn = null) {
    const run = async () => {
        try {
            const startEl = document.getElementById('historyStartDate');
            const endEl = document.getElementById('historyEndDate');
            const start = startEl ? startEl.value : null;
            const end = endEl ? endEl.value : null;
            let url = '/api/history/analytics';
            const params = new URLSearchParams();
            if (start) params.append('start_date', start);
            if (end) params.append('end_date', end);
            if (params.toString()) url += '?' + params.toString();

            const res = await fetch(url);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            globalAnalyticsData = await res.json();

            const totals = globalAnalyticsData.totals || {};
            const setVal = (id, val) => {
                const el = document.getElementById(id);
                if (el) el.textContent = String(val);
            };
            setVal('total-sessions', totals.total_sessions || 0);
            setVal('total-hunts', (totals.all_time_hunts || 0).toLocaleString());
            setVal('total-battles', (totals.all_time_battles || 0).toLocaleString());
            setVal('total-cmds', (totals.all_time_commands || 0).toLocaleString());
            setVal('totalCaptchasSolved', (totals.all_time_captchas || 0).toLocaleString());

            window.populateSessionDropdown();
            setTimeout(() => renderCharts(), 60);
        } catch (_e) {
            showToast('Failed to load session analytics', 'error');
        }
    };
    if (btn) await withButtonLock(btn, run, 'Loading...');
    else await run();
};

window.populateSessionDropdown = function () {
    const dropdown = document.getElementById('session-select');
    if (!dropdown) return;
    if (!globalAnalyticsData || !Array.isArray(globalAnalyticsData.sessions)) {
        dropdown.innerHTML = '<option value="all">ALL SESSIONS IN RANGE</option>';
        return;
    }
    const currentVal = dropdown.value;
    let html = '<option value="all">ALL SESSIONS IN RANGE</option>';
    globalAnalyticsData.sessions.forEach(s => {
        const d = s.start_time ? new Date(s.start_time * 1000).toLocaleString() : `Session ${s.id}`;
        html += `<option value="${escapeAttr(s.id)}">Session ${escapeHtml(s.id)} — ${escapeHtml(d)}</option>`;
    });
    dropdown.innerHTML = html;
    if (currentVal && dropdown.querySelector(`option[value="${CSS.escape(currentVal)}"]`)) {
        dropdown.value = currentVal;
    }
};

function getFilteredSessions() {
    if (!globalAnalyticsData || !Array.isArray(globalAnalyticsData.sessions)) return [];
    const dropdown = document.getElementById('session-select');
    const selected = dropdown ? dropdown.value : 'all';
    if (selected === 'all') return globalAnalyticsData.sessions;
    return globalAnalyticsData.sessions.filter(s => String(s.id) === String(selected));
}

function showChartEmpty(canvasId, message) {
    const el = document.getElementById(canvasId);
    if (!el || !el.parentElement) return;
    const parent = el.parentElement;
    el.style.display = 'none';
    let placeholder = parent.querySelector('.chart-empty-msg');
    if (!placeholder) {
        placeholder = document.createElement('div');
        placeholder.className = 'chart-empty-msg';
        parent.appendChild(placeholder);
    }
    placeholder.textContent = message;
    placeholder.style.display = 'flex';
}

function clearChartEmpty(canvasId) {
    const el = document.getElementById(canvasId);
    if (!el || !el.parentElement) return;
    el.style.display = '';
    const placeholder = el.parentElement.querySelector('.chart-empty-msg');
    if (placeholder) placeholder.style.display = 'none';
}

window.renderCharts = function renderCharts() {
    if (!globalAnalyticsData || typeof Chart === 'undefined') return;
    const sessions = getFilteredSessions();

    const sessEl = document.getElementById('sessionChart');
    if (sessEl) {
        if (!sessions.length) {
            showChartEmpty('sessionChart', 'No session data in selected range');
            if (sessChart) { sessChart.destroy(); sessChart = null; }
        } else {
            clearChartEmpty('sessionChart');
            const sctx = sessEl.getContext('2d');
            if (sessChart) sessChart.destroy();
            const revSessions = [...sessions].reverse();
            sessChart = new Chart(sctx, {
                type: 'bar',
                data: {
                    labels: revSessions.map(s => s.start_time ? `S${s.id} (${new Date(s.start_time * 1000).toLocaleDateString()})` : `S${s.id}`),
                    datasets: [
                        { label: 'Hunts', data: revSessions.map(s => s.stats?.hunts || 0), backgroundColor: '#E11D48', borderRadius: 4 },
                        { label: 'Battles', data: revSessions.map(s => s.stats?.battles || 0), backgroundColor: '#38BDF8', borderRadius: 4 },
                        { label: 'Captchas', data: revSessions.map(s => s.stats?.captchas || 0), backgroundColor: '#10B981', borderRadius: 4 }
                    ]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: {
                        x: { grid: { display: false }, ticks: { color: '#A1A1AA' } },
                        y: { grid: { color: 'rgba(239, 68, 68, 0.1)' }, ticks: { color: '#A1A1AA' } }
                    },
                    plugins: { legend: { labels: { color: '#D4D4D8' } } }
                }
            });
        }
    }

    const cashEl = document.getElementById('cashHistoryChart');
    if (cashEl) {
        const cashData = Array.isArray(globalAnalyticsData.cash_history) ? globalAnalyticsData.cash_history : [];
        if (!cashData.length) {
            showChartEmpty('cashHistoryChart', 'No cash history recorded');
            if (cashChart) { cashChart.destroy(); cashChart = null; }
        } else {
            clearChartEmpty('cashHistoryChart');
            const cctx = cashEl.getContext('2d');
            if (cashChart) cashChart.destroy();
            cashChart = new Chart(cctx, {
                type: 'line',
                data: {
                    labels: cashData.map(c => c.timestamp ? (c.timestamp.split(' ')[1] || c.timestamp) : ''),
                    datasets: [{
                        label: 'Cowoncy',
                        data: cashData.map(c => c.amount),
                        borderColor: '#F59E0B',
                        backgroundColor: 'rgba(245, 158, 11, 0.12)',
                        fill: true,
                        tension: 0.35,
                        pointRadius: cashData.length > 30 ? 0 : 3
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                    scales: {
                        x: { display: cashData.length <= 30, ticks: { color: '#A1A1AA', maxRotation: 0 } },
                        y: { grid: { color: 'rgba(239, 68, 68, 0.1)' }, ticks: { color: '#A1A1AA' } }
                    }
                }
            });
        }
    }

    const pieEl = document.getElementById('pieChart');
    if (pieEl) {
        let totalHunts = 0, totalBattles = 0, totalCaptchas = 0, totalOther = 0;
        sessions.forEach(s => {
            totalHunts += s.stats?.hunts || 0;
            totalBattles += s.stats?.battles || 0;
            totalCaptchas += s.stats?.captchas || 0;
            totalOther += Math.max(0, (s.stats?.commands || 0) - (s.stats?.hunts || 0) - (s.stats?.battles || 0) - (s.stats?.captchas || 0));
        });
        const total = totalHunts + totalBattles + totalCaptchas + totalOther;
        if (total === 0) {
            showChartEmpty('pieChart', 'No activity data');
            if (pieChart) { pieChart.destroy(); pieChart = null; }
        } else {
            clearChartEmpty('pieChart');
            const pctx = pieEl.getContext('2d');
            if (pieChart) pieChart.destroy();
            pieChart = new Chart(pctx, {
                type: 'doughnut',
                data: {
                    labels: ['Hunts', 'Battles', 'Captchas', 'Other'],
                    datasets: [{
                        data: [totalHunts, totalBattles, totalCaptchas, totalOther],
                        backgroundColor: ['#E11D48', '#38BDF8', '#10B981', '#71717A'],
                        borderWidth: 0
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: '70%',
                    plugins: { legend: { position: 'right', labels: { color: '#D4D4D8' } } }
                }
            });
        }
    }
};
