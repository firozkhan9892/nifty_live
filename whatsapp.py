import logging
import requests

logger = logging.getLogger(__name__)

_API_URL = "https://graph.facebook.com/v17.0/{phone_id}/messages"

def send_message(token, phone_id, to_number, text):
    url = _API_URL.format(phone_id=phone_id)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to_number,
        "type": "text",
        "text": {"body": text},
    }
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=15)
        if resp.status_code == 200:
            logger.info(f"WhatsApp sent to {to_number}")
            return True
        else:
            logger.error(f"WhatsApp error {resp.status_code}: {resp.text}")
            return False
    except Exception as e:
        logger.error(f"WhatsApp send failed: {e}")
        return False

def send_signal(config, signal_text):
    if not config.WA_TOKEN or not config.WA_PHONE_ID or not config.WA_TO:
        logger.warning("WhatsApp not configured (set WA_TOKEN, WA_PHONE_ID, WA_TO)")
        return False
    return send_message(config.WA_TOKEN, config.WA_PHONE_ID, config.WA_TO, signal_text)
