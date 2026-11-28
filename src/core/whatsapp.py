"""
NMS Flora - WhatsApp delivery

Sends the frozen cycle bill PDF to a dealer's WhatsApp number through the
official **WhatsApp Cloud API** (Meta Graph API). This is the only supported
way to send unattended messages from a local server: no browser automation,
no unofficial clients.

Configuration (environment variables):
    NMS_FLORA_WHATSAPP_TOKEN       Permanent/system-user access token
    NMS_FLORA_WHATSAPP_PHONE_ID    WhatsApp Business phone-number ID
    NMS_FLORA_WHATSAPP_API_VERSION Graph API version (default: v21.0)
    NMS_FLORA_WHATSAPP_ENABLED     Set to 0 to disable sending

If the token/phone ID are missing, the sender reports ``configured = False``.
The caller still freezes the bill and stores the PDF, so nothing is lost and
the owner can download/print or retry after configuring WhatsApp.

Note: Business-initiated messages outside WhatsApp's 24-hour customer-service
window require an approved message template. Meta's error is surfaced verbatim
(without the token) so the owner can act on it.
"""

import json
import logging
import mimetypes
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

logger = logging.getLogger("nms_flora.whatsapp")

DEFAULT_API_VERSION = 'v21.0'
GRAPH_ROOT = 'https://graph.facebook.com'
DEFAULT_UTILITY_TEMPLATE = 'bill_cycle_statement'
DEFAULT_REMINDER_TEMPLATE = 'daily_entry_reminder'


def format_cycle_label(cycle_key: str) -> str:
    """Formats '2026-11-H1' into human-readable 'Nov H1'."""
    parts = str(cycle_key or '').strip().split('-')
    if len(parts) == 3:
        try:
            dt = datetime(int(parts[0]), int(parts[1]), 1)
            return f"{dt.strftime('%b')} {parts[2]}"
        except ValueError:
            pass
    return str(cycle_key or '')


class WhatsAppError(RuntimeError):
    """A safe, owner-readable WhatsApp delivery failure."""


def normalize_phone(raw: Any) -> Optional[str]:
    """Normalises an Indian mobile number to international digits.

    `9944271913`, `09944271913`, `+91 99442 71913` and `91-9944271913` all
    become `919944271913`. Returns None when the number is unusable.
    """
    digits = re.sub(r'\D', '', '' if raw is None else str(raw))
    if not digits:
        return None
    if digits.startswith('00'):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith('0'):
        digits = digits[1:]
    if len(digits) == 10:
        digits = '91' + digits
    elif digits.startswith('91') and len(digits) == 12:
        pass
    elif not (10 <= len(digits) <= 15):
        return None
    return digits if 10 <= len(digits) <= 15 else None


class _UrllibTransport:
    """Tiny stdlib HTTP transport so the sender has no external dependencies."""

    def post_json(self, url: str, headers: Dict[str, str], payload: Dict[str, Any]) -> Dict[str, Any]:
        body = json.dumps(payload).encode('utf-8')
        headers = dict(headers)
        headers['Content-Type'] = 'application/json'
        return self._request(url, headers, body)

    def post_multipart(
        self,
        url: str,
        headers: Dict[str, str],
        fields: Dict[str, str],
        file_field: str,
        file_name: str,
        file_bytes: bytes,
    ) -> Dict[str, Any]:
        boundary = '----NMSFlora' + uuid.uuid4().hex
        parts = []
        for key, value in fields.items():
            parts.append(f'--{boundary}\r\n'.encode('ascii'))
            parts.append(
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode('ascii')
            )
            parts.append(str(value).encode('utf-8'))
            parts.append(b'\r\n')
        mime = mimetypes.guess_type(file_name)[0] or 'application/pdf'
        parts.append(f'--{boundary}\r\n'.encode('ascii'))
        parts.append(
            (
                f'Content-Disposition: form-data; name="{file_field}"; '
                f'filename="{file_name}"\r\n'
                f'Content-Type: {mime}\r\n\r\n'
            ).encode('utf-8')
        )
        parts.append(file_bytes)
        parts.append(f'\r\n--{boundary}--\r\n'.encode('ascii'))
        body = b''.join(parts)

        headers = dict(headers)
        headers['Content-Type'] = f'multipart/form-data; boundary={boundary}'
        return self._request(url, headers, body)

    @staticmethod
    def _request(url: str, headers: Dict[str, str], body: bytes) -> Dict[str, Any]:
        request = urllib.request.Request(url, data=body, headers=headers, method='POST')
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = ''
            try:
                detail = exc.read().decode('utf-8', errors='replace')
            except Exception:
                pass
            message = _extract_error(detail) or detail[:300] or str(exc)
            raise WhatsAppError(f"WhatsApp API error {exc.code}: {message}") from None
        except urllib.error.URLError as exc:
            raise WhatsAppError(f"WhatsApp network error: {exc.reason}") from None
        try:
            return json.loads(raw.decode('utf-8')) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise WhatsAppError("WhatsApp returned an unreadable response.") from None


def _extract_error(body: str) -> str:
    try:
        data = json.loads(body)
        error = data.get('error') or {}
        message = error.get('message') or ''
        code = error.get('code')
        if message:
            return f"{message} (code {code})" if code else message
    except Exception:
        pass
    return ''


class WhatsAppCloudSender:
    provider = 'whatsapp_cloud_api'

    def __init__(self, transport=None):
        self.token = (os.environ.get('NMS_FLORA_WHATSAPP_TOKEN') or '').strip()
        self.phone_id = (os.environ.get('NMS_FLORA_WHATSAPP_PHONE_ID') or '').strip()
        self.api_version = (
            os.environ.get('NMS_FLORA_WHATSAPP_API_VERSION') or DEFAULT_API_VERSION
        ).strip() or DEFAULT_API_VERSION
        self.enabled = os.environ.get('NMS_FLORA_WHATSAPP_ENABLED', '1') != '0'
        self.transport = transport or _UrllibTransport()

    @property
    def configured(self) -> bool:
        return bool(self.enabled and self.token and self.phone_id)

    def status(self) -> Dict[str, Any]:
        return {
            'channel': 'WHATSAPP',
            'provider': self.provider,
            'configured': self.configured,
            'enabled': self.enabled,
            'api_version': self.api_version,
            'phone_number_id_set': bool(self.phone_id),
            'token_set': bool(self.token),
        }

    def _headers(self) -> Dict[str, str]:
        return {'Authorization': f'Bearer {self.token}'}

    def send_document(
        self,
        recipient: str,
        pdf_bytes: bytes,
        filename: str,
        caption: str = '',
    ) -> Dict[str, Any]:
        """Uploads the PDF and sends it as a WhatsApp document message."""
        if not self.configured:
            raise WhatsAppError(
                "WhatsApp Cloud API is not configured. Set "
                "NMS_FLORA_WHATSAPP_TOKEN and NMS_FLORA_WHATSAPP_PHONE_ID."
            )
        to = normalize_phone(recipient)
        if not to:
            raise WhatsAppError("Dealer WhatsApp number is missing or invalid.")

        base = f"{GRAPH_ROOT}/{self.api_version}/{self.phone_id}"
        safe_name = re.sub(r'[^A-Za-z0-9._-]+', '_', filename or 'bill.pdf')
        if not safe_name.lower().endswith('.pdf'):
            safe_name += '.pdf'

        media = self.transport.post_multipart(
            f"{base}/media",
            self._headers(),
            {'messaging_product': 'whatsapp', 'type': 'document'},
            'file',
            safe_name,
            pdf_bytes,
        )
        media_id = media.get('id') if isinstance(media, dict) else None
        if not media_id:
            raise WhatsAppError("WhatsApp did not return a media id for the PDF.")

        payload = {
            'messaging_product': 'whatsapp',
            'recipient_type': 'individual',
            'to': to,
            'type': 'document',
            'document': {
                'id': media_id,
                'filename': safe_name,
                'caption': (caption or '')[:900],
            },
        }
        response = self.transport.post_json(
            f"{base}/messages", self._headers(), payload
        )
        message_id = None
        if isinstance(response, dict):
            messages = response.get('messages') or []
            if messages:
                message_id = messages[0].get('id')
        return {
            'provider': self.provider,
            'recipient': to,
            'message_id': message_id,
            'media_id': media_id,
        }

    def upload_media(
        self,
        file_bytes: bytes,
        filename: str,
        media_type: str = 'document',
    ) -> str:
        """Uploads media to WhatsApp Cloud API POST /media and returns media_id."""
        if not self.configured:
            raise WhatsAppError(
                "WhatsApp Cloud API is not configured. Set "
                "NMS_FLORA_WHATSAPP_TOKEN and NMS_FLORA_WHATSAPP_PHONE_ID."
            )
        base = f"{GRAPH_ROOT}/{self.api_version}/{self.phone_id}"
        safe_name = re.sub(r'[^A-Za-z0-9._-]+', '_', filename or 'bill.pdf')
        if not safe_name.lower().endswith('.pdf'):
            safe_name += '.pdf'
        media = self.transport.post_multipart(
            f"{base}/media",
            self._headers(),
            {'messaging_product': 'whatsapp', 'type': media_type},
            'file',
            safe_name,
            file_bytes,
        )
        media_id = media.get('id') if isinstance(media, dict) else None
        if not media_id:
            raise WhatsAppError("WhatsApp did not return a media id for the file.")
        return str(media_id)

    def send_text(self, recipient: str, body: str) -> Dict[str, Any]:
        """Sends a text message via WhatsApp Cloud API (e.g. owner failure alerts)."""
        if not self.configured:
            raise WhatsAppError(
                "WhatsApp Cloud API is not configured. Set "
                "NMS_FLORA_WHATSAPP_TOKEN and NMS_FLORA_WHATSAPP_PHONE_ID."
            )
        to = normalize_phone(recipient)
        if not to:
            raise WhatsAppError("Recipient WhatsApp number is missing or invalid.")
        base = f"{GRAPH_ROOT}/{self.api_version}/{self.phone_id}"
        payload = {
            'messaging_product': 'whatsapp',
            'recipient_type': 'individual',
            'to': to,
            'type': 'text',
            'text': {'preview_url': False, 'body': (body or '')[:4096]},
        }
        response = self.transport.post_json(
            f"{base}/messages", self._headers(), payload
        )
        message_id = None
        if isinstance(response, dict):
            messages = response.get('messages') or []
            if messages:
                message_id = messages[0].get('id')
        return {
            'provider': self.provider,
            'recipient': to,
            'message_id': message_id,
        }

    def send_template(
        self,
        recipient: str,
        template_name: str,
        language_code: str = 'en',
        components: Optional[list] = None,
    ) -> Dict[str, Any]:
        """Sends an approved Meta WhatsApp template message."""
        if not self.configured:
            raise WhatsAppError(
                "WhatsApp Cloud API is not configured. Set "
                "NMS_FLORA_WHATSAPP_TOKEN and NMS_FLORA_WHATSAPP_PHONE_ID."
            )
        to = normalize_phone(recipient)
        if not to:
            raise WhatsAppError("Recipient WhatsApp number is missing or invalid.")
        base = f"{GRAPH_ROOT}/{self.api_version}/{self.phone_id}"
        template_obj: Dict[str, Any] = {
            'name': template_name,
            'language': {'code': language_code},
        }
        if components:
            template_obj['components'] = components
        payload = {
            'messaging_product': 'whatsapp',
            'recipient_type': 'individual',
            'to': to,
            'type': 'template',
            'template': template_obj,
        }
        response = self.transport.post_json(
            f"{base}/messages", self._headers(), payload
        )
        message_id = None
        if isinstance(response, dict):
            messages = response.get('messages') or []
            if messages:
                message_id = messages[0].get('id')
        return {
            'provider': self.provider,
            'recipient': to,
            'message_id': message_id,
            'template_name': template_name,
        }

    def send_cycle_bill_template(
        self,
        recipient: str,
        dealer_name: str,
        cycle_label: str,
        net_amount: Any,
        pdf_bytes: bytes,
        filename: str,
        media_id: Optional[str] = None,
        template_name: Optional[str] = None,
        language_code: str = 'en',
    ) -> Dict[str, Any]:
        """Sends the approved UTILITY template 'bill_cycle_statement' with frozen PDF."""
        if not self.configured:
            raise WhatsAppError(
                "WhatsApp Cloud API is not configured. Set "
                "NMS_FLORA_WHATSAPP_TOKEN and NMS_FLORA_WHATSAPP_PHONE_ID."
            )
        to = normalize_phone(recipient)
        if not to:
            raise WhatsAppError("Dealer WhatsApp number is missing or invalid.")

        safe_name = re.sub(r'[^A-Za-z0-9._-]+', '_', filename or 'bill.pdf')
        if not safe_name.lower().endswith('.pdf'):
            safe_name += '.pdf'

        resolved_media_id = (media_id or '').strip()
        if not resolved_media_id:
            resolved_media_id = self.upload_media(pdf_bytes, safe_name, media_type='document')

        try:
            amt_dec = Decimal(str(net_amount or 0)).quantize(Decimal('0.01'))
            amt_text = f"Rs. {amt_dec:,.2f}"
        except (InvalidOperation, ValueError):
            amt_text = f"Rs. {net_amount}"

        tpl = (
            template_name
            or os.environ.get('NMS_FLORA_WHATSAPP_TEMPLATE')
            or DEFAULT_UTILITY_TEMPLATE
        ).strip()

        components = [
            {
                'type': 'header',
                'parameters': [
                    {
                        'type': 'document',
                        'document': {
                            'id': resolved_media_id,
                            'filename': safe_name,
                        },
                    }
                ],
            },
            {
                'type': 'body',
                'parameters': [
                    {'type': 'text', 'text': str(dealer_name or 'Dealer')},
                    {'type': 'text', 'text': str(cycle_label or '')},
                    {'type': 'text', 'text': amt_text},
                ],
            },
        ]
        res = self.send_template(
            to, tpl, language_code=language_code, components=components
        )
        res['media_id'] = resolved_media_id
        res['category'] = 'utility'
        return res
