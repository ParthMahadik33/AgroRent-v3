from flask import Blueprint, current_app, jsonify, request
from twilio.request_validator import RequestValidator
from twilio.twiml.messaging_response import MessagingResponse

from backend.config import TWILIO_AUTH_TOKEN, TWILIO_VALIDATE_SIGNATURE
from backend.features.whatsapp.handler import handle_whatsapp_message

whatsapp_bp = Blueprint('whatsapp', __name__)


def _reconstruct_public_url(req) -> str:
    """
    Reconstruct the public request URL as signed by Twilio, honoring
    X-Forwarded-Proto and X-Forwarded-Host headers set by Render / ngrok.
    """
    proto = (req.headers.get('X-Forwarded-Proto') or req.scheme or 'http').split(',')[0].strip()
    host = (req.headers.get('X-Forwarded-Host') or req.host or '').split(',')[0].strip()
    if not host:
        return req.url
    url = f"{proto}://{host}{req.path}"
    if req.query_string:
        url = f"{url}?{req.query_string.decode('utf-8', errors='replace')}"
    return url


def _is_valid_twilio_request(req) -> tuple:
    """
    Validate Twilio's X-Twilio-Signature header.
    Returns (is_valid: bool, status_code: int, error_message: str | None).
    """
    if not TWILIO_VALIDATE_SIGNATURE:
        return True, 200, None
    if current_app.config.get('TESTING') and not current_app.config.get('ENFORCE_TWILIO_SIGNATURE'):
        return True, 200, None

    auth_token = TWILIO_AUTH_TOKEN
    if not auth_token:
        return False, 503, 'Twilio webhook verification is not configured on server.'

    signature = req.headers.get('X-Twilio-Signature', '').strip()
    if not signature:
        return False, 403, 'Missing X-Twilio-Signature header.'

    validator = RequestValidator(auth_token)
    params = req.form.to_dict(flat=True)
    # Try public proxy-reconstructed URL first, then direct request.url
    candidate_urls = [_reconstruct_public_url(req)]
    if req.url not in candidate_urls:
        candidate_urls.append(req.url)

    for url in candidate_urls:
        if validator.validate(url, params, signature):
            return True, 200, None

    return False, 403, 'Invalid Twilio request signature.'


@whatsapp_bp.route('/whatsapp', methods=['POST'])
def whatsapp_webhook():
    is_valid, status_code, err_msg = _is_valid_twilio_request(request)
    if not is_valid:
        return jsonify({'success': False, 'error': err_msg}), status_code

    from_number = request.form.get('From', '')
    body = request.form.get('Body', '').strip()
    media_url = request.form.get('MediaUrl0', None)

    print(f"📱 Message from {from_number}: {body}")

    reply = handle_whatsapp_message(from_number, body, media_url)

    resp = MessagingResponse()
    resp.message(reply)
    return str(resp)
