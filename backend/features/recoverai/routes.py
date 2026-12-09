"""
RecoverAI Merchant Command Center Routes & Backend APIs.
Exposes operational dashboards, live metrics, case explorer, "Why did it do that?" inspector,
merchant escalations management, live recovery engine trigger, and demo simulation controls.
"""

import os
import json
from functools import wraps
from flask import Blueprint, render_template, request, jsonify, session, current_app, redirect, url_for
from backend.config import BASE_DIR, RECOVERAI_ADMIN_EMAILS, RECOVERAI_ALLOWED_ROLES
from backend.database import (
    get_db,
    get_recoverai_metrics,
    get_recoverai_cases,
    get_recoverai_case_detail,
    get_recoverai_escalations,
    update_recovery_escalation_status,
    get_pending_recovery_attempts,
    simulate_recovery_completion,
    seed_demo_recovery_cases,
    reset_demo_recovery_cases,
    get_payment_attempt_by_id,
)
from backend.features.recoverai.audit import get_audit_trail
from backend.features.recoverai.orchestrator import process_recovery_attempt
from backend.utils.auth import login_required

recoverai_bp = Blueprint('recoverai', __name__)


def _is_authorized_merchant(user_id) -> bool:
    """
    Verify the authenticated user holds an admin/merchant role (or configured admin email).
    Prevents standard farmer accounts from accessing operator recovery APIs or dashboards.
    """
    if not user_id:
        return False
    conn = get_db()
    try:
        row = conn.execute(
            'SELECT role, email FROM users WHERE id = ?',
            (int(user_id),),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return False
    role = (row['role'] or 'farmer').strip().lower()
    email = (row['email'] or '').strip().lower()
    return role in RECOVERAI_ALLOWED_ROLES or email in RECOVERAI_ADMIN_EMAILS


def merchant_api_required(f):
    """
    Ensure API callers are authenticated merchants/admins or running in test environment.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if current_app.config.get('TESTING'):
            return f(*args, **kwargs)
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'Unauthorized. Merchant authentication required to access RecoverAI APIs.'
            }), 401
        if not _is_authorized_merchant(user_id):
            return jsonify({
                'success': False,
                'error': 'Forbidden. Admin or merchant role required to access RecoverAI APIs.'
            }), 403
        return f(*args, **kwargs)
    return decorated_function


# =====================================================================
# HTML DASHBOARD ROUTE
# =====================================================================

@recoverai_bp.route('/recoverai', methods=['GET'])
def dashboard_view():
    """
    Render the RecoverAI Merchant Command Center desktop-first interface.
    """
    if not current_app.config.get('TESTING'):
        user_id = session.get('user_id')
        if not user_id:
            return redirect(url_for('signin'))
        if not _is_authorized_merchant(user_id):
            return jsonify({
                'success': False,
                'error': 'Forbidden. Admin or merchant role required to view RecoverAI Command Center.'
            }), 403
    return render_template('recoverai.html')


# =====================================================================
# METRICS & ANALYTICS APIs
# =====================================================================

@recoverai_bp.route('/api/recoverai/metrics', methods=['GET'])
@merchant_api_required
def get_metrics_endpoint():
    """
    Retrieve live calculated metrics and recovery funnel counts from the database.
    Does not use hardcoded or fabricated figures.
    """
    try:
        metrics = get_recoverai_metrics()
        return jsonify({
            'success': True,
            'metrics': metrics,
        }), 200
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Failed to retrieve RecoverAI metrics: {str(exc)}'
        }), 500


# =====================================================================
# CASE EXPLORER APIs
# =====================================================================

@recoverai_bp.route('/api/recoverai/cases', methods=['GET'])
@merchant_api_required
def get_cases_endpoint():
    """
    Search and filter payment recovery cases with comprehensive filters.
    """
    try:
        status = request.args.get('status')
        recovery_status = request.args.get('recovery_status')
        category = request.args.get('category')
        action = request.args.get('action')
        risk = request.args.get('risk')
        min_amount = request.args.get('min_amount', type=float)
        max_amount = request.args.get('max_amount', type=float)
        search = request.args.get('search')
        funnel_stage = request.args.get('funnel_stage')
        limit = request.args.get('limit', default=50, type=int)
        offset = request.args.get('offset', default=0, type=int)

        cases, total_count = get_recoverai_cases(
            status=status,
            recovery_status=recovery_status,
            category=category,
            action=action,
            risk=risk,
            min_amount=min_amount,
            max_amount=max_amount,
            search=search,
            funnel_stage=funnel_stage,
            limit=limit,
            offset=offset,
        )

        return jsonify({
            'success': True,
            'cases': cases,
            'total': total_count,
            'limit': limit,
            'offset': offset,
        }), 200
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Failed to fetch cases: {str(exc)}'
        }), 500


@recoverai_bp.route('/api/recoverai/cases/<int:attempt_id>', methods=['GET'])
@merchant_api_required
def get_case_detail_endpoint(attempt_id: int):
    """
    Deep inspection endpoint: "Why Did It Do That?".
    Provides full transaction, failure, AI diagnosis, policy rules evaluated,
    bounded execution details, attempt lineage, and chronological audit trail.
    """
    try:
        case_data = get_recoverai_case_detail(attempt_id)
        if not case_data:
            return jsonify({
                'success': False,
                'error': f'Payment recovery case #{attempt_id} not found.'
            }), 404

        return jsonify({
            'success': True,
            'case': case_data,
        }), 200
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Failed to retrieve case #{attempt_id} detail: {str(exc)}'
        }), 500


@recoverai_bp.route('/api/recoverai/cases/<int:attempt_id>/audit', methods=['GET'])
@merchant_api_required
def get_case_audit_endpoint(attempt_id: int):
    """
    Retrieve the immutable chronological audit trail for a specific recovery attempt.
    """
    try:
        trail = get_audit_trail(attempt_id)
        return jsonify({
            'success': True,
            'attempt_id': attempt_id,
            'audit_trail': trail,
        }), 200
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Failed to retrieve audit trail for attempt #{attempt_id}: {str(exc)}'
        }), 500


# =====================================================================
# MERCHANT ESCALATIONS APIs
# =====================================================================

@recoverai_bp.route('/api/recoverai/escalations', methods=['GET'])
@merchant_api_required
def get_escalations_endpoint():
    """
    List open and reviewed merchant review items from recovery_escalations.
    """
    try:
        status_filter = request.args.get('status')
        escalations = get_recoverai_escalations(status=status_filter)
        return jsonify({
            'success': True,
            'escalations': escalations,
        }), 200
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Failed to retrieve escalations: {str(exc)}'
        }), 500


@recoverai_bp.route('/api/recoverai/escalations/<int:escalation_id>/status', methods=['POST'])
@merchant_api_required
def update_escalation_status_endpoint(escalation_id: int):
    """
    Allow merchant to mark an escalation as REVIEWED or RESOLVED.
    Invariant: Does NOT automatically change payment status.
    """
    try:
        body = request.get_json(silent=True) or {}
        new_status = (body.get('status') or '').strip().upper()
        notes = body.get('notes')

        if new_status not in {'OPEN', 'REVIEWED', 'RESOLVED'}:
            return jsonify({
                'success': False,
                'error': f"Invalid escalation status '{new_status}'. Allowed: OPEN, REVIEWED, RESOLVED."
            }), 400

        updated = update_recovery_escalation_status(
            escalation_id=escalation_id,
            status=new_status,
            notes=notes,
        )

        if not updated:
            return jsonify({
                'success': False,
                'error': f'Escalation #{escalation_id} not found or update failed.'
            }), 404

        return jsonify({
            'success': True,
            'escalation_id': escalation_id,
            'status': new_status,
            'message': f'Escalation #{escalation_id} successfully marked {new_status}.'
        }), 200
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Failed to update escalation #{escalation_id}: {str(exc)}'
        }), 500


# =====================================================================
# LIVE RECOVERY ENGINE OPERATOR ENDPOINT
# =====================================================================

@recoverai_bp.route('/api/recoverai/run', methods=['POST'])
@merchant_api_required
def run_recovery_engine_endpoint():
    """
    Operator action: Runs the recovery orchestrator on eligible pending payment failures.
    Processes each attempt through:
    Context -> Deterministic Policy -> Advisory AI -> Reconciliation -> Bounded Action -> Audit.
    Returns live step-by-step processing output for the UI event stream.
    """
    try:
        body = request.get_json(silent=True) or {}
        single_attempt_id = body.get('attempt_id')

        attempts_to_process = []
        if single_attempt_id:
            att = get_payment_attempt_by_id(int(single_attempt_id))
            if att:
                attempts_to_process.append(dict(att))
            else:
                return jsonify({
                    'success': False,
                    'error': f'Payment attempt #{single_attempt_id} not found.'
                }), 404
        else:
            attempts_to_process = get_pending_recovery_attempts(limit=10)

        results = []
        for att in attempts_to_process:
            aid = int(att['id'])
            try:
                rec_res = process_recovery_attempt(attempt_id=aid)

                # Build readable timeline log for the operator stream
                timeline = []
                for event in rec_res.audit_trail:
                    timeline.append({
                        'timestamp': event.get('created_at', ''),
                        'event_type': event.get('event_type'),
                        'actor': event.get('actor'),
                        'action': event.get('action'),
                        'reason': event.get('reason'),
                    })

                results.append({
                    'attempt_id': aid,
                    'rental_id': rec_res.rental_id,
                    'status': rec_res.status,
                    'action_taken': rec_res.action_taken,
                    'is_idempotent_skip': rec_res.is_idempotent_skip,
                    'reason': rec_res.policy_decision.reason if rec_res.policy_decision else None,
                    'ai_diagnosis': rec_res.ai_diagnosis.diagnosis if rec_res.ai_diagnosis else None,
                    'action_details': rec_res.action_details,
                    'timeline': timeline,
                })
            except Exception as item_err:
                results.append({
                    'attempt_id': aid,
                    'rental_id': att.get('rental_id'),
                    'status': 'ERROR',
                    'action_taken': 'NONE',
                    'error': str(item_err),
                    'timeline': [],
                })

        return jsonify({
            'success': True,
            'processed_count': len(results),
            'results': results,
        }), 200
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Recovery engine execution failed: {str(exc)}'
        }), 500


# =====================================================================
# DEMO & TEST MODE SIMULATION APIS
# =====================================================================

@recoverai_bp.route('/api/recoverai/demo/seed', methods=['POST'])
@merchant_api_required
def seed_demo_endpoint():
    """
    Seeds a representative set of 5 payment failure scenarios for live operator testing.
    """
    try:
        created_ids = seed_demo_recovery_cases()
        return jsonify({
            'success': True,
            'created_attempts': created_ids,
            'message': f'Successfully seeded {len(created_ids)} realistic demo failure cases.',
        }), 200
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Failed to seed demo cases: {str(exc)}'
        }), 500


@recoverai_bp.route('/api/recoverai/demo/reset', methods=['POST'])
@merchant_api_required
def reset_demo_endpoint():
    """
    Safely and idempotently removes demo-seeded records and their dependent recovery data.
    Guarantees organic merchant and rental records are 100% preserved.
    """
    try:
        deleted_count = reset_demo_recovery_cases()
        return jsonify({
            'success': True,
            'deleted_count': deleted_count,
            'message': f'Successfully cleared {deleted_count} demo recovery records. Live data preserved.',
        }), 200
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Failed to reset demo cases: {str(exc)}'
        }), 500


@recoverai_bp.route('/api/recoverai/demo/simulate-payment', methods=['POST'])
@merchant_api_required
def simulate_payment_endpoint():
    """
    Simulates a customer completing an actioned payment link or retry order in Demo Mode.
    The outcome is flagged strictly as simulated (is_simulated=1) and separated from
    actual Razorpay-confirmed revenue.
    """
    try:
        body = request.get_json(silent=True) or {}
        attempt_id = body.get('attempt_id')
        if not attempt_id:
            return jsonify({
                'success': False,
                'error': 'Missing attempt_id in request body.'
            }), 400

        result = simulate_recovery_completion(int(attempt_id))
        status_code = 200 if result.get('success') else 400
        return jsonify(result), status_code
    except Exception as exc:
        return jsonify({
            'success': False,
            'error': f'Simulation failed: {str(exc)}'
        }), 500


# =====================================================================
# EVALUATION LAB BENCHMARK APIS
# =====================================================================

@recoverai_bp.route('/api/recoverai/evaluation', methods=['GET'])
@merchant_api_required
def get_evaluation_metrics_endpoint():
    """
    Returns the reproducible evaluation lab benchmark results comparing
    RecoverAI against baseline strategies.
    Reads persisted evaluation/results.json or runs evaluation if missing.
    """
    try:
        results_file = os.path.join(BASE_DIR, "evaluation", "results.json")

        if not os.path.exists(results_file):
            from evaluation.run_evaluation import run_evaluation
            run_evaluation()

        with open(results_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        return jsonify({
            "success": True,
            "evaluation": data,
        }), 200
    except Exception as exc:
        return jsonify({
            "success": False,
            "error": f"Failed to retrieve evaluation results: {str(exc)}",
        }), 500

