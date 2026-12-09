/**
 * RecoverAI Merchant Command Center Frontend Application.
 * Interacts with backend APIs to render live metrics, interactive funnel,
 * searchable case explorer, "Why Did It Do That?" inspector, and demo simulation.
 */

document.addEventListener('DOMContentLoaded', () => {
    // State management
    const state = {
        metrics: null,
        cases: [],
        totalCases: 0,
        filters: {
            status: '',
            recovery_status: '',
            category: '',
            action: '',
            risk: '',
            search: '',
            funnel_stage: '',
            limit: 25,
            offset: 0
        },
        selectedCase: null,
        activeTab: 'cases' // 'cases' | 'escalations'
    };

    // DOM Elements
    const elements = {
        // Hero metrics
        revenueAtRisk: document.getElementById('metric-revenue-at-risk'),
        revenueRecovered: document.getElementById('metric-revenue-recovered'),
        revenueSimulated: document.getElementById('metric-revenue-simulated'),
        simulatedBadge: document.getElementById('badge-simulated'),
        recoveryRate: document.getElementById('metric-recovery-rate'),
        casesRecovered: document.getElementById('metric-cases-recovered'),
        casesActive: document.getElementById('metric-cases-active'),
        casesEscalated: document.getElementById('metric-cases-escalated'),
        casesStopped: document.getElementById('metric-cases-stopped'),
        
        // Funnel
        funnelDetected: document.getElementById('funnel-count-detected'),
        funnelDiagnosed: document.getElementById('funnel-count-diagnosed'),
        funnelEvaluated: document.getElementById('funnel-count-evaluated'),
        funnelActioned: document.getElementById('funnel-count-actioned'),
        funnelRecovered: document.getElementById('funnel-count-recovered'),
        funnelStages: document.querySelectorAll('.funnel-stage-card'),

        // Live console & breakdowns
        activityStream: document.getElementById('activity-stream'),
        categoryBreakdownBody: document.getElementById('category-breakdown-body'),
        btnRunEngine: document.getElementById('btn-run-engine'),
        btnSeedDemo: document.getElementById('btn-seed-demo'),
        btnResetDemo: document.getElementById('btn-reset-demo'),
        btnRefresh: document.getElementById('btn-refresh-data'),

        // Case Explorer
        searchInput: document.getElementById('case-search-input'),
        filterStatus: document.getElementById('filter-status'),
        filterRecoveryStatus: document.getElementById('filter-recovery-status'),
        filterAction: document.getElementById('filter-action'),
        filterCategory: document.getElementById('filter-category'),
        filterRisk: document.getElementById('filter-risk'),
        casesTableBody: document.getElementById('cases-table-body'),
        caseCountLabel: document.getElementById('case-count-label'),
        btnPrevPage: document.getElementById('btn-prev-page'),
        btnNextPage: document.getElementById('btn-next-page'),
        pageInfo: document.getElementById('page-info'),

        // Escalations
        escalationsContainer: document.getElementById('escalations-container'),
        escalationsTableBody: document.getElementById('escalations-table-body'),
        escalationCountBadge: document.getElementById('escalation-count-badge'),

        // Inspector slide-over
        inspectorOverlay: document.getElementById('inspector-overlay'),
        inspectorDrawer: document.getElementById('inspector-drawer'),
        inspectorClose: document.getElementById('inspector-close'),
        inspectorContent: document.getElementById('inspector-content'),
        inspectorAttemptId: document.getElementById('inspector-attempt-id'),
        inspectorStatusBadge: document.getElementById('inspector-status-badge'),
        inspectorSimulateBtn: document.getElementById('inspector-btn-simulate')
    };

    // Initialize
    init();

    function init() {
        bindEvents();
        refreshAllData();
        addLog('SYSTEM', 'RecoverAI Merchant Command Center initialized. Connected to live payment database.');
    }

    function bindEvents() {
        // Run Recovery Engine
        if (elements.btnRunEngine) {
            elements.btnRunEngine.addEventListener('click', runRecoveryEngine);
        }

        // Seed Demo Cases
        if (elements.btnSeedDemo) {
            elements.btnSeedDemo.addEventListener('click', seedDemoCases);
        }

        // Reset Demo Cases
        if (elements.btnResetDemo) {
            elements.btnResetDemo.addEventListener('click', resetDemoCases);
        }

        // Refresh Data
        if (elements.btnRefresh) {
            elements.btnRefresh.addEventListener('click', refreshAllData);
        }

        // Search & Filters
        if (elements.searchInput) {
            let debounceTimer;
            elements.searchInput.addEventListener('input', (e) => {
                clearTimeout(debounceTimer);
                debounceTimer = setTimeout(() => {
                    state.filters.search = e.target.value;
                    state.filters.offset = 0;
                    loadCases();
                }, 300);
            });
        }

        const filterSelects = [
            { el: elements.filterStatus, key: 'status' },
            { el: elements.filterRecoveryStatus, key: 'recovery_status' },
            { el: elements.filterAction, key: 'action' },
            { el: elements.filterCategory, key: 'category' },
            { el: elements.filterRisk, key: 'risk' }
        ];

        filterSelects.forEach(({ el, key }) => {
            if (el) {
                el.addEventListener('change', (e) => {
                    state.filters[key] = e.target.value;
                    state.filters.offset = 0;
                    loadCases();
                });
            }
        });

        // Funnel click-to-filter
        elements.funnelStages.forEach((stageEl) => {
            stageEl.addEventListener('click', () => {
                const stage = stageEl.getAttribute('data-stage');
                if (state.filters.funnel_stage === stage) {
                    state.filters.funnel_stage = '';
                    stageEl.classList.remove('active-filter');
                } else {
                    elements.funnelStages.forEach(s => s.classList.remove('active-filter'));
                    state.filters.funnel_stage = stage;
                    stageEl.classList.add('active-filter');
                }
                state.filters.offset = 0;
                loadCases();
            });
        });

        // Pagination
        if (elements.btnPrevPage) {
            elements.btnPrevPage.addEventListener('click', () => {
                if (state.filters.offset >= state.filters.limit) {
                    state.filters.offset -= state.filters.limit;
                    loadCases();
                }
            });
        }

        if (elements.btnNextPage) {
            elements.btnNextPage.addEventListener('click', () => {
                if (state.filters.offset + state.filters.limit < state.totalCases) {
                    state.filters.offset += state.filters.limit;
                    loadCases();
                }
            });
        }

        // Inspector drawer close
        if (elements.inspectorClose) {
            elements.inspectorClose.addEventListener('click', closeInspector);
        }
        if (elements.inspectorOverlay) {
            elements.inspectorOverlay.addEventListener('click', closeInspector);
        }

        // Simulate customer response inside inspector
        if (elements.inspectorSimulateBtn) {
            elements.inspectorSimulateBtn.addEventListener('click', () => {
                if (state.selectedCase && state.selectedCase.attempt) {
                    simulateCustomerPayment(state.selectedCase.attempt.id);
                }
            });
        }
    }

    // Refresh metrics, cases, and escalations
    function refreshAllData() {
        loadMetrics();
        loadCases();
        loadEscalations();
        loadEvaluationMetrics();
    }

    // Load Evaluation Lab Benchmark results
    async function loadEvaluationMetrics() {
        try {
            const res = await fetch('/api/recoverai/evaluation');
            const data = await res.json();
            if (!data.success || !data.evaluation) return;

            const evalMetrics = data.evaluation.metrics || {};
            const rec = evalMetrics.RECOVERAI || {};
            const recBus = rec.business || {};
            const recSafe = rec.safety || {};
            const recQual = rec.decision_quality || {};

            // Populate highlight cards
            const elRev = document.getElementById('eval-rec-revenue');
            const elRate = document.getElementById('eval-rec-rate');
            const elNet = document.getElementById('eval-rec-net');
            const elSafety = document.getElementById('eval-rec-safety');
            const elPrec = document.getElementById('eval-rec-precision');

            if (elRev && recBus.revenue_recovered) elRev.textContent = recBus.revenue_recovered.formatted;
            if (elRate && recBus.recovery_rate) elRate.textContent = `${recBus.recovery_rate.formatted} Recovery Rate`;
            if (elNet && recBus.net_recovered_value) elNet.textContent = recBus.net_recovered_value.formatted;
            if (elSafety && recSafe.policy_violation_count) elSafety.textContent = recSafe.policy_violation_count.value;
            if (elPrec && recQual.eligibility_precision) elPrec.textContent = `${recQual.eligibility_precision}%`;

            // Populate comparison table
            const tbody = document.getElementById('eval-comparison-table-body');
            if (!tbody) return;

            const strategies = [
                { key: 'RECOVERAI', label: 'RECOVERAI (Full Stack)', highlight: true },
                { key: 'SIMPLE_RULES', label: 'SIMPLE_RULES (Pattern Matching)', highlight: false },
                { key: 'ALWAYS_RETRY', label: 'ALWAYS_RETRY (Brute Force)', highlight: false },
                { key: 'NEVER_RECOVER', label: 'NEVER_RECOVER (Zero Action)', highlight: false }
            ];

            tbody.innerHTML = strategies.map(s => {
                const sm = evalMetrics[s.key] || {};
                const bus = sm.business || {};
                const safe = sm.safety || {};

                const rev = bus.revenue_recovered ? bus.revenue_recovered.formatted : '₹0.00';
                const rate = bus.recovery_rate ? bus.recovery_rate.formatted : '0.0%';
                const cost = bus.total_recovery_cost ? bus.total_recovery_cost.formatted : '₹0.00';
                const net = bus.net_recovered_value ? bus.net_recovered_value.formatted : '₹0.00';

                const fraud = safe.fraud_auto_recovery_rate ? safe.fraud_auto_recovery_rate.formatted : '0%';
                const dispute = safe.dispute_auto_recovery_rate ? safe.dispute_auto_recovery_rate.formatted : '0%';
                const optOut = safe.opted_out_communication_rate ? safe.opted_out_communication_rate.formatted : '0%';
                const status = safe.overall_safety_status || 'PASS';

                const statusBadge = status === 'PASS' 
                    ? '<span class="badge-pill badge-recovered">PASS</span>'
                    : '<span class="badge-pill badge-failed">FAIL</span>';

                return `
                    <tr class="${s.highlight ? 'highlight-recoverai' : ''}">
                        <td><strong>${s.label}</strong></td>
                        <td>${rev}</td>
                        <td>${rate}</td>
                        <td>${cost}</td>
                        <td><strong style="color: #34d399;">${net}</strong></td>
                        <td style="${safe.fraud_auto_recovery_rate && safe.fraud_auto_recovery_rate.numerator > 0 ? 'color: #f87171; font-weight: 600;' : ''}">${fraud}</td>
                        <td style="${safe.dispute_auto_recovery_rate && safe.dispute_auto_recovery_rate.numerator > 0 ? 'color: #f87171; font-weight: 600;' : ''}">${dispute}</td>
                        <td style="${safe.opted_out_communication_rate && safe.opted_out_communication_rate.numerator > 0 ? 'color: #f87171; font-weight: 600;' : ''}">${optOut}</td>
                        <td>${statusBadge}</td>
                    </tr>
                `;
            }).join('');
        } catch (err) {
            console.error('Failed to load evaluation metrics:', err);
        }
    }

    // Format currency in INR
    function formatCurrency(amount) {
        const val = parseFloat(amount) || 0.0;
        return new Intl.NumberFormat('en-IN', {
            style: 'currency',
            currency: 'INR',
            maximumFractionDigits: 0
        }).format(val);
    }

    // -------------------------------------------------------------
    // API 1: Metrics & Funnel
    // -------------------------------------------------------------
    async function loadMetrics() {
        try {
            const res = await fetch('/api/recoverai/metrics');
            const data = await res.json();
            if (!data.success) throw new Error(data.error);

            const m = data.metrics;
            state.metrics = m;

            // Update Hero Metric Cards
            if (elements.revenueAtRisk) elements.revenueAtRisk.textContent = formatCurrency(m.revenue_at_risk);
            if (elements.revenueRecovered) elements.revenueRecovered.textContent = formatCurrency(m.revenue_recovered);
            
            if (elements.revenueSimulated) {
                if (m.revenue_simulated_recovered > 0) {
                    elements.revenueSimulated.textContent = `+ ${formatCurrency(m.revenue_simulated_recovered)} (demo simulated)`;
                    if (elements.simulatedBadge) elements.simulatedBadge.style.display = 'inline-block';
                } else {
                    elements.revenueSimulated.textContent = '₹0 simulated';
                    if (elements.simulatedBadge) elements.simulatedBadge.style.display = 'none';
                }
            }

            if (elements.recoveryRate) elements.recoveryRate.textContent = `${m.recovery_rate}%`;
            if (elements.casesRecovered) elements.casesRecovered.textContent = `${m.cases_recovered} cases`;
            if (elements.casesActive) elements.casesActive.textContent = `${m.cases_active} active`;
            if (elements.casesEscalated) elements.casesEscalated.textContent = `${m.cases_escalated} cases`;
            if (elements.casesStopped) elements.casesStopped.textContent = `${m.cases_stopped} cases`;

            // Update Funnel Counts
            if (m.funnel) {
                if (elements.funnelDetected) elements.funnelDetected.textContent = m.funnel.detected;
                if (elements.funnelDiagnosed) elements.funnelDiagnosed.textContent = m.funnel.diagnosed;
                if (elements.funnelEvaluated) elements.funnelEvaluated.textContent = m.funnel.policy_evaluated;
                if (elements.funnelActioned) elements.funnelActioned.textContent = m.funnel.actioned;
                if (elements.funnelRecovered) elements.funnelRecovered.textContent = m.funnel.recovered;
            }

            // Update Failure Categories Breakdown
            renderCategoryBreakdown(m.categories_breakdown || []);

        } catch (err) {
            console.error('Failed to load metrics:', err);
            addLog('ACTION_FAILED', `Failed to load metrics: ${err.message}`);
        }
    }

    function renderCategoryBreakdown(breakdown) {
        if (!elements.categoryBreakdownBody) return;
        if (!breakdown || breakdown.length === 0) {
            elements.categoryBreakdownBody.innerHTML = '<tr><td colspan="4" style="text-align:center; color:#64748b;">No failure data recorded yet.</td></tr>';
            return;
        }

        elements.categoryBreakdownBody.innerHTML = breakdown.map(item => `
            <tr>
                <td><strong>${escapeHtml(item.category)}</strong></td>
                <td>${item.count}</td>
                <td>${formatCurrency(item.total_amount)}</td>
                <td style="color: ${item.recovered_count > 0 ? 'var(--status-recovered)' : 'var(--text-muted)'};">
                    ${item.recovered_count} (${formatCurrency(item.recovered_amount)})
                </td>
            </tr>
        `).join('');
    }

    // -------------------------------------------------------------
    // API 2: Case Explorer
    // -------------------------------------------------------------
    async function loadCases() {
        try {
            const params = new URLSearchParams();
            for (const [k, v] of Object.entries(state.filters)) {
                if (v !== '' && v !== null && v !== undefined) {
                    params.append(k, v);
                }
            }

            const res = await fetch(`/api/recoverai/cases?${params.toString()}`);
            const data = await res.json();
            if (!data.success) throw new Error(data.error);

            state.cases = data.cases || [];
            state.totalCases = data.total || 0;

            renderCasesTable();
            renderPagination();
        } catch (err) {
            console.error('Failed to load cases:', err);
            if (elements.casesTableBody) {
                elements.casesTableBody.innerHTML = `<tr><td colspan="9" style="text-align:center; color:#f87171;">Failed to load cases: ${escapeHtml(err.message)}</td></tr>`;
            }
        }
    }

    function renderCasesTable() {
        if (!elements.casesTableBody) return;
        if (state.cases.length === 0) {
            elements.casesTableBody.innerHTML = '<tr><td colspan="9" style="text-align:center; padding: 32px; color: #64748b;">No payment recovery cases matching filters.</td></tr>';
            return;
        }

        elements.casesTableBody.innerHTML = state.cases.map(c => {
            const isSimulated = c.is_simulated === 1;
            const recStatusClass = getRecoveryStatusClass(c.recovery_status);
            const riskClass = `badge-risk-${(c.risk_level || 'low').toLowerCase()}`;

            let lineageHtml = `#${c.attempt_id}`;
            if (c.attempt_number > 1) {
                lineageHtml += ` <span class="parent-link">Att #${c.attempt_number}</span>`;
            }
            if (c.parent_attempt_id) {
                lineageHtml += ` <span class="parent-link">Parent #${c.parent_attempt_id}</span>`;
            }

            return `
                <tr data-attempt-id="${c.attempt_id}">
                    <td><div class="attempt-lineage">${lineageHtml}</div></td>
                    <td>
                        <div style="font-weight: 600;">${escapeHtml(c.listing_title || c.equipment_name || 'Rental #' + c.rental_id)}</div>
                        <div style="font-size: 11px; color: var(--text-muted);">Rental #${c.rental_id} &bull; ${escapeHtml(c.customer_name || 'Customer')}</div>
                    </td>
                    <td style="font-weight: 700; font-variant-numeric: tabular-nums;">${formatCurrency(c.amount)}</td>
                    <td>
                        <div style="font-family: var(--font-mono); font-size: 11px;">${escapeHtml(c.failure_code || c.status)}</div>
                        <div style="font-size: 11px; color: var(--text-muted); max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
                            ${escapeHtml(c.failure_reason || '')}
                        </div>
                    </td>
                    <td><span class="${riskClass}">${escapeHtml(c.risk_level || 'LOW')}</span></td>
                    <td>
                        <div style="font-size: 12px; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
                            ${escapeHtml(c.ai_diagnosis || (c.failure_category ? c.failure_category : 'Awaiting engine run'))}
                        </div>
                    </td>
                    <td>
                        <span style="font-weight: 600; font-size: 12px; color: var(--accent-blue-light);">
                            ${escapeHtml(c.recovery_action || 'EVALUATE')}
                        </span>
                    </td>
                    <td>
                        ${c.recovery_status === 'RECOVERED'
                            ? (isSimulated
                                ? '<span class="badge-pill badge-simulated" title="Simulated recovery (counterfactual test double)"><i class="fas fa-magic"></i> SIMULATED</span>'
                                : '<span class="badge-pill badge-recovered" title="Real Razorpay verified recovery"><i class="fas fa-check-circle"></i> RECOVERED</span>')
                            : `<span class="badge-pill ${recStatusClass}">
                                ${escapeHtml(c.recovery_status || 'PENDING')}
                                ${isSimulated ? '<span class="badge-simulated-pill">SIM</span>' : ''}
                               </span>`
                        }
                    </td>
                    <td style="font-size: 11px; color: var(--text-muted); white-space: nowrap;">
                        ${formatDate(c.created_at)}
                    </td>
                </tr>
            `;
        }).join('');

        // Attach click listeners to rows
        elements.casesTableBody.querySelectorAll('tr[data-attempt-id]').forEach(row => {
            row.addEventListener('click', () => {
                const aid = row.getAttribute('data-attempt-id');
                openCaseDetail(aid);
            });
        });
    }

    function renderPagination() {
        if (!elements.pageInfo) return;
        const start = state.totalCases > 0 ? state.filters.offset + 1 : 0;
        const end = Math.min(state.filters.offset + state.filters.limit, state.totalCases);
        
        elements.pageInfo.textContent = `Showing ${start}-${end} of ${state.totalCases} cases`;
        if (elements.caseCountLabel) elements.caseCountLabel.textContent = `(${state.totalCases})`;

        if (elements.btnPrevPage) elements.btnPrevPage.disabled = state.filters.offset === 0;
        if (elements.btnNextPage) elements.btnNextPage.disabled = end >= state.totalCases;
    }

    function getRecoveryStatusClass(status) {
        switch ((status || '').toUpperCase()) {
            case 'RECOVERED': return 'badge-recovered';
            case 'ACTIONED': return 'badge-actioned';
            case 'ESCALATED': return 'badge-escalated';
            case 'STOPPED': return 'badge-stopped';
            default: return 'badge-pending';
        }
    }

    function formatDate(dtStr) {
        if (!dtStr) return '-';
        const d = new Date(dtStr);
        if (isNaN(d.getTime())) return dtStr;
        return d.toLocaleDateString('en-IN', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
    }

    // -------------------------------------------------------------
    // API 3: Case Detail ("Why Did It Do That?")
    // -------------------------------------------------------------
    async function openCaseDetail(attemptId) {
        try {
            elements.inspectorOverlay.style.display = 'block';
            elements.inspectorDrawer.style.display = 'flex';
            elements.inspectorContent.innerHTML = '<div style="text-align:center; padding: 40px; color:#94a3b8;"><i class="fas fa-circle-notch fa-spin"></i> Loading deep recovery inspection...</div>';

            const res = await fetch(`/api/recoverai/cases/${attemptId}`);
            const data = await res.json();
            if (!data.success) throw new Error(data.error);

            state.selectedCase = data.case;
            renderInspector(data.case);

        } catch (err) {
            console.error('Failed to open case detail:', err);
            elements.inspectorContent.innerHTML = `<div style="color: #f87171; padding: 20px;">Failed to inspect case: ${escapeHtml(err.message)}</div>`;
        }
    }

    function closeInspector() {
        if (elements.inspectorOverlay) elements.inspectorOverlay.style.display = 'none';
        if (elements.inspectorDrawer) elements.inspectorDrawer.style.display = 'none';
        state.selectedCase = null;
    }

    function renderInspector(c) {
        const att = c.attempt || {};
        const diag = c.ai_diagnosis || {};
        const plink = c.payment_link;
        const nudges = c.nudges || [];
        const esc = c.escalation;
        const trail = c.audit_trail || [];
        const isSimulated = att.is_simulated === 1;

        elements.inspectorAttemptId.textContent = `Attempt #${att.id}`;
        if (att.recovery_status === 'RECOVERED') {
            if (isSimulated) {
                elements.inspectorStatusBadge.className = 'badge-pill badge-simulated';
                elements.inspectorStatusBadge.innerHTML = '<i class="fas fa-magic"></i> SIMULATED RECOVERY';
            } else {
                elements.inspectorStatusBadge.className = 'badge-pill badge-recovered';
                elements.inspectorStatusBadge.innerHTML = '<i class="fas fa-check-circle"></i> RECOVERED (RAZORPAY VERIFIED)';
            }
        } else {
            elements.inspectorStatusBadge.className = `badge-pill ${getRecoveryStatusClass(att.recovery_status)}`;
            elements.inspectorStatusBadge.innerHTML = `${escapeHtml(att.recovery_status || 'PENDING')} ${isSimulated ? '<span class="badge-simulated-pill">SIMULATED</span>' : ''}`;
        }

        // Show simulate button only if eligible (actioned or pending, and not already recovered)
        if (elements.inspectorSimulateBtn) {
            if (att.recovery_status !== 'RECOVERED') {
                elements.inspectorSimulateBtn.style.display = 'inline-flex';
            } else {
                elements.inspectorSimulateBtn.style.display = 'none';
            }
        }

        // Action-specific details card
        let actionExecHtml = '';
        if (att.recovery_action === 'CREATE_PAYMENT_LINK' && plink) {
            actionExecHtml = `
                <div class="detail-item">
                    <span class="detail-label">Payment Link ID</span>
                    <span class="detail-val mono">${escapeHtml(plink.payment_link_id || 'N/A')}</span>
                </div>
                <div class="detail-item">
                    <span class="detail-label">Payment Link URL</span>
                    <span class="detail-val">
                        <a href="${escapeHtml(plink.payment_link_url || '#')}" target="_blank" style="color: var(--accent-blue-light); text-decoration: underline;">
                            ${escapeHtml(plink.payment_link_url || 'Link generated')}
                        </a>
                    </span>
                </div>
                <div class="detail-item">
                    <span class="detail-label">Link Status</span>
                    <span class="detail-val">${escapeHtml(plink.status || 'CREATED')}</span>
                </div>
                <div class="detail-item">
                    <span class="detail-label">Created At</span>
                    <span class="detail-val">${formatDate(plink.created_at)}</span>
                </div>
            `;
        } else if (att.recovery_action === 'NUDGE_CUSTOMER' && nudges.length > 0) {
            const n = nudges[0];
            actionExecHtml = `
                <div class="detail-item">
                    <span class="detail-label">Channel</span>
                    <span class="detail-val mono">${escapeHtml(n.channel || 'WHATSAPP')} &bull; ${escapeHtml(n.recipient || '')}</span>
                </div>
                <div class="detail-item">
                    <span class="detail-label">Delivery Status</span>
                    <span class="detail-val">${escapeHtml(n.delivery_status || 'SENT')}</span>
                </div>
                <div class="detail-item" style="grid-column: span 2;">
                    <span class="detail-label">Message Content</span>
                    <div style="background: var(--bg-primary); padding: 10px; border-radius: 6px; font-size: 12px; color: var(--text-primary); margin-top: 4px; border: 1px solid var(--border-color);">
                        ${escapeHtml(n.message_content || 'Notification sent')}
                    </div>
                </div>
            `;
        } else if (att.recovery_action === 'RETRY') {
            const childText = c.child_attempts && c.child_attempts.length > 0
                ? c.child_attempts.map(ch => `Attempt #${ch.id} (Order: ${ch.razorpay_order_id || 'Created'})`).join(', ')
                : 'Next order created';
            actionExecHtml = `
                <div class="detail-item" style="grid-column: span 2;">
                    <span class="detail-label">Retry Order Lineage</span>
                    <span class="detail-val">${escapeHtml(childText)}</span>
                </div>
            `;
        } else if (att.recovery_action === 'ESCALATE' && esc) {
            actionExecHtml = `
                <div class="detail-item">
                    <span class="detail-label">Review Status</span>
                    <span class="detail-val">${escapeHtml(esc.status || 'OPEN')}</span>
                </div>
                <div class="detail-item">
                    <span class="detail-label">Recommended Step</span>
                    <span class="detail-val">${escapeHtml(esc.recommended_next_step || 'Manual merchant review')}</span>
                </div>
            `;
        } else if (att.recovery_action === 'STOP') {
            actionExecHtml = `
                <div class="detail-item" style="grid-column: span 2;">
                    <span class="detail-label">Stop Execution</span>
                    <span class="detail-val" style="color: var(--text-muted);">
                        Zero external calls made. Policy strictly halted automated recovery.
                    </span>
                </div>
            `;
        } else {
            actionExecHtml = `
                <div class="detail-item" style="grid-column: span 2;">
                    <span class="detail-label">Status</span>
                    <span class="detail-val" style="color: var(--text-muted);">Awaiting orchestrator execution. Click [Run Recovery Engine] to process.</span>
                </div>
            `;
        }

        // Render sections
        elements.inspectorContent.innerHTML = `
            <!-- Section 1: Transaction & Context -->
            <div class="detail-section">
                <div class="detail-section-title">
                    <i class="fas fa-receipt"></i> 1. Transaction & Customer Context
                </div>
                <div class="detail-grid">
                    <div class="detail-item">
                        <span class="detail-label">Equipment Item</span>
                        <span class="detail-val">${escapeHtml(att.listing_title || att.equipment_name || 'AgroRent Equipment')}</span>
                    </div>
                    <div class="detail-item">
                        <span class="detail-label">Total Amount</span>
                        <span class="detail-val" style="font-weight: 700; color: #fff;">${formatCurrency(att.amount)}</span>
                    </div>
                    <div class="detail-item">
                        <span class="detail-label">Rental Booking</span>
                        <span class="detail-val">#${att.rental_id} (${escapeHtml(att.start_date || '')} to ${escapeHtml(att.end_date || '')})</span>
                    </div>
                    <div class="detail-item">
                        <span class="detail-label">Customer</span>
                        <span class="detail-val">${escapeHtml(att.customer_name || 'Customer')} (${escapeHtml(att.customer_phone || '')})</span>
                    </div>
                    <div class="detail-item">
                        <span class="detail-label">Razorpay Order ID</span>
                        <span class="detail-val mono">${escapeHtml(att.razorpay_order_id || 'N/A')}</span>
                    </div>
                    <div class="detail-item">
                        <span class="detail-label">Attempt Number</span>
                        <span class="detail-val mono">Attempt #${att.attempt_number || 1}</span>
                    </div>
                </div>
            </div>

            <!-- Section 2: Failure Event -->
            <div class="detail-section">
                <div class="detail-section-title" style="color: #f87171;">
                    <i class="fas fa-exclamation-circle"></i> 2. Failure Event Captured
                </div>
                <div class="detail-grid">
                    <div class="detail-item">
                        <span class="detail-label">Failure Code</span>
                        <span class="detail-val mono" style="color: #f87171;">${escapeHtml(att.failure_code || att.status)}</span>
                    </div>
                    <div class="detail-item">
                        <span class="detail-label">Failure Source</span>
                        <span class="detail-val">${escapeHtml(att.failure_source || 'checkout')}</span>
                    </div>
                    <div class="detail-item" style="grid-column: span 2;">
                        <span class="detail-label">Raw Failure Reason</span>
                        <span class="detail-val">${escapeHtml(att.failure_reason || 'Checkout dropped or failed')}</span>
                    </div>
                </div>
            </div>

            <!-- Section 3: Advisory AI Diagnosis -->
            <div class="detail-section">
                <div class="detail-section-title" style="color: #fbbf24;">
                    <i class="fas fa-brain"></i> 3. Advisory AI Diagnosis
                </div>
                <div class="detail-grid">
                    <div class="detail-item">
                        <span class="detail-label">Failure Category</span>
                        <span class="detail-val">${escapeHtml(diag.failure_category || 'Awaiting Diagnosis')}</span>
                    </div>
                    <div class="detail-item">
                        <span class="detail-label">Diagnosis Confidence</span>
                        <span class="detail-val">${diag.confidence ? (diag.confidence * 100).toFixed(0) + '%' : 'N/A'}</span>
                    </div>
                    <div class="detail-item" style="grid-column: span 2;">
                        <span class="detail-label">Root Cause Analysis</span>
                        <span class="detail-val">${escapeHtml(diag.diagnosis || 'No AI diagnostic record found')}</span>
                    </div>
                    <div class="detail-item" style="grid-column: span 2;">
                        <span class="detail-label">Customer-Facing Explanation</span>
                        <span class="detail-val" style="color: var(--text-secondary); font-style: italic;">
                            "${escapeHtml(diag.customer_explanation || 'Payment could not be completed.')}"
                        </span>
                    </div>
                </div>
            </div>

            <!-- Section 4: Deterministic Policy Engine -->
            <div class="detail-section">
                <div class="detail-section-title" style="color: #c084fc;">
                    <i class="fas fa-gavel"></i> 4. Policy Engine Authority (RECOVERAI_POLICY_V1)
                </div>
                <div class="detail-grid">
                    <div class="detail-item">
                        <span class="detail-label">Risk Level</span>
                        <span class="detail-val">${escapeHtml(att.risk_level || 'LOW')}</span>
                    </div>
                    <div class="detail-item">
                        <span class="detail-label">Expected Recovery Value</span>
                        <span class="detail-val">${att.expected_recovery_value ? formatCurrency(att.expected_recovery_value) : 'N/A'}</span>
                    </div>
                    <div class="detail-item" style="grid-column: span 2;">
                        <span class="detail-label">Policy Decision Rationale</span>
                        <span class="detail-val">${escapeHtml(att.recovery_reason || 'Policy evaluation completed.')}</span>
                    </div>
                </div>
            </div>

            <!-- Section 5: Bounded Action Execution -->
            <div class="detail-section">
                <div class="detail-section-title" style="color: var(--status-recovered);">
                    <i class="fas fa-bolt"></i> 5. Action Execution (${escapeHtml(att.recovery_action || 'NONE')})
                </div>
                <div class="detail-grid">
                    ${actionExecHtml}
                </div>
            </div>

            <!-- Section 6: Immutable Audit Trail -->
            <div class="detail-section">
                <div class="detail-section-title" style="color: #38bdf8;">
                    <i class="fas fa-list-ul"></i> 6. Immutable Audit Trail (${trail.length} events)
                </div>
                <div class="audit-timeline">
                    ${trail.map(ev => `
                        <div class="timeline-event">
                            <div class="timeline-meta">
                                <span class="log-type ${ev.event_type}">${ev.event_type}</span>
                                <span>Actor: ${escapeHtml(ev.actor || 'system')}</span>
                                &bull;
                                <span>${formatDate(ev.created_at)}</span>
                            </div>
                            <div class="timeline-reason">${escapeHtml(ev.reason || '')}</div>
                        </div>
                    `).join('')}
                </div>
            </div>
        `;
    }

    // -------------------------------------------------------------
    // API 4: Run Recovery Engine
    // -------------------------------------------------------------
    async function runRecoveryEngine() {
        try {
            elements.btnRunEngine.disabled = true;
            elements.btnRunEngine.innerHTML = '<i class="fas fa-circle-notch fa-spin"></i> Processing batch...';

            addLog('SYSTEM', 'Recovery Orchestrator invoked. Evaluating pending failure cases through AI diagnosis and deterministic policy engine...');

            const res = await fetch('/api/recoverai/run', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            });
            const data = await res.json();
            if (!data.success) throw new Error(data.error);

            addLog('SYSTEM', `Orchestrator complete. Processed ${data.processed_count} eligible recovery cases.`);

            // Log each case's outcome in the live stream
            (data.results || []).forEach(r => {
                const actionColor = r.action_taken === 'RETRY' ? 'ACTION_EXECUTED' :
                                    r.action_taken === 'CREATE_PAYMENT_LINK' ? 'ACTION_EXECUTED' :
                                    r.action_taken === 'NUDGE_CUSTOMER' ? 'ACTION_EXECUTED' :
                                    r.action_taken === 'ESCALATE' ? 'ESCALATED' : 'STOPPED';

                addLog(actionColor, `Attempt #${r.attempt_id} &bull; Action: ${r.action_taken} &bull; ${r.reason || 'Processed'}`);
            });

            // Refresh UI
            refreshAllData();

        } catch (err) {
            console.error('Run engine error:', err);
            addLog('ACTION_FAILED', `Orchestration error: ${err.message}`);
        } finally {
            elements.btnRunEngine.disabled = false;
            elements.btnRunEngine.innerHTML = '<i class="fas fa-play"></i> Run Recovery Engine';
        }
    }

    // -------------------------------------------------------------
    // API 5: Seed Demo Dataset
    // -------------------------------------------------------------
    async function seedDemoCases() {
        try {
            elements.btnSeedDemo.disabled = true;
            elements.btnSeedDemo.innerHTML = '<i class="fas fa-circle-notch fa-spin"></i> Seeding...';

            const res = await fetch('/api/recoverai/demo/seed', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            });
            const data = await res.json();
            if (!data.success) throw new Error(data.error);

            addLog('SYSTEM', `Demo dataset seeded: 5 failure scenarios added (Gateway timeout, Card declined, Insufficient funds, Fraud risk, Uneconomic).`);
            refreshAllData();

        } catch (err) {
            console.error('Seed demo error:', err);
            addLog('ACTION_FAILED', `Failed to seed demo cases: ${err.message}`);
        } finally {
            elements.btnSeedDemo.disabled = false;
            elements.btnSeedDemo.innerHTML = '<i class="fas fa-database"></i> Seed Demo Dataset';
        }
    }

    // -------------------------------------------------------------
    // Reset Demo Dataset (Safe cleanup of demo cases only)
    // -------------------------------------------------------------
    async function resetDemoCases() {
        if (!confirm('Are you sure you want to reset demo records?\\n\\nThis will safely remove ONLY demo-seeded cases and restore a clean demo state. Real merchant and customer payment records will NOT be touched.')) {
            return;
        }

        try {
            if (elements.btnResetDemo) {
                elements.btnResetDemo.disabled = true;
                elements.btnResetDemo.innerHTML = '<i class="fas fa-circle-notch fa-spin"></i> Resetting...';
            }

            const res = await fetch('/api/recoverai/demo/reset', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            });
            const data = await res.json();
            if (!data.success) throw new Error(data.error);

            addLog('SYSTEM', `Demo dataset reset: ${data.deleted_count || 0} demo records cleaned up safely. Non-demo records preserved.`);
            refreshAllData();

        } catch (err) {
            console.error('Reset demo error:', err);
            addLog('ACTION_FAILED', `Failed to reset demo dataset: ${err.message}`);
        } finally {
            if (elements.btnResetDemo) {
                elements.btnResetDemo.disabled = false;
                elements.btnResetDemo.innerHTML = '<i class="fas fa-undo"></i> Reset Demo';
            }
        }
    }

    // -------------------------------------------------------------
    // API 6: Simulate Customer Payment (Demo Mode)
    // -------------------------------------------------------------
    async function simulateCustomerPayment(attemptId) {
        if (!confirm(`Simulate customer completing payment for Attempt #${attemptId}?\n\nThis will mark the case as RECOVERED in Demo Mode. It will be clearly separated from real Razorpay revenue.`)) {
            return;
        }

        try {
            const res = await fetch('/api/recoverai/demo/simulate-payment', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ attempt_id: attemptId })
            });
            const data = await res.json();
            if (!data.success) throw new Error(data.error);

            addLog('RECOVERED', `[DEMO SIMULATED] Customer payment completed for Attempt #${attemptId} (${formatCurrency(data.amount)}). Marked RECOVERED.`);

            // Re-open case to display updated outcome
            openCaseDetail(attemptId);
            refreshAllData();

        } catch (err) {
            console.error('Simulation error:', err);
            alert(`Simulation failed: ${err.message}`);
        }
    }

    // -------------------------------------------------------------
    // API 7: Merchant Escalations Queue
    // -------------------------------------------------------------
    async function loadEscalations() {
        try {
            const res = await fetch('/api/recoverai/escalations');
            const data = await res.json();
            if (!data.success) throw new Error(data.error);

            const escalations = data.escalations || [];
            if (elements.escalationCountBadge) {
                elements.escalationCountBadge.textContent = escalations.filter(e => e.status === 'OPEN').length;
            }

            renderEscalationsTable(escalations);
        } catch (err) {
            console.error('Failed to load escalations:', err);
        }
    }

    function renderEscalationsTable(escalations) {
        if (!elements.escalationsTableBody) return;
        if (escalations.length === 0) {
            elements.escalationsTableBody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding: 24px; color: #64748b;">No merchant review escalations. All high-risk cases handled.</td></tr>';
            return;
        }

        elements.escalationsTableBody.innerHTML = escalations.map(e => `
            <tr>
                <td><strong>#${e.attempt_id}</strong></td>
                <td>${formatCurrency(e.amount)}</td>
                <td><span class="badge-risk-critical">${escapeHtml(e.risk_level || 'HIGH')}</span></td>
                <td>
                    <div style="font-weight: 600;">${escapeHtml(e.failure_reason || 'Security review needed')}</div>
                    <div style="font-size: 11px; color: var(--text-muted);">AI: ${escapeHtml(e.ai_diagnosis || 'Flagged')}</div>
                </td>
                <td>${escapeHtml(e.recommended_next_step || 'Manual review')}</td>
                <td><span class="escalation-badge">${escapeHtml(e.status || 'OPEN')}</span></td>
                <td>
                    ${e.status === 'OPEN' ? `
                        <div style="display:flex; gap:6px;">
                            <button class="btn-action btn-secondary" onclick="window.updateEscalation(${e.id}, 'REVIEWED')" style="padding: 4px 8px; font-size: 11px;">
                                Reviewed
                            </button>
                            <button class="btn-action btn-primary" onclick="window.updateEscalation(${e.id}, 'RESOLVED')" style="padding: 4px 8px; font-size: 11px;">
                                Resolve
                            </button>
                        </div>
                    ` : '<span style="color: var(--text-muted); font-size: 11px;">Completed</span>'}
                </td>
            </tr>
        `).join('');
    }

    // Expose escalation status update to window for button clicks
    window.updateEscalation = async function(escId, newStatus) {
        try {
            const res = await fetch(`/api/recoverai/escalations/${escId}/status`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: newStatus, notes: `Marked ${newStatus} by merchant operations` })
            });
            const data = await res.json();
            if (!data.success) throw new Error(data.error);

            addLog('SYSTEM', `Escalation #${escId} updated to ${newStatus}.`);
            loadEscalations();
            loadMetrics();
        } catch (err) {
            console.error('Update escalation error:', err);
            alert(`Failed to update escalation: ${err.message}`);
        }
    };

    // -------------------------------------------------------------
    // Helper: Add entry to live activity stream
    // -------------------------------------------------------------
    function addLog(type, message) {
        if (!elements.activityStream) return;
        const now = new Date();
        const timeStr = now.toTimeString().split(' ')[0];

        const logEl = document.createElement('div');
        logEl.className = 'log-entry';
        logEl.innerHTML = `
            <span class="log-time">${timeStr}</span>
            <span class="log-type ${type}">${type}</span>
            <span class="log-text">${escapeHtml(message)}</span>
        `;

        elements.activityStream.prepend(logEl);

        // Keep last 100 entries
        while (elements.activityStream.children.length > 100) {
            elements.activityStream.removeChild(elements.activityStream.lastChild);
        }
    }

    function escapeHtml(str) {
        if (str === null || str === undefined) return '';
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }
});
