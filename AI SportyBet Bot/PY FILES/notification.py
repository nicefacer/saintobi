import requests
import urllib.parse
import sys
import os

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
try:
    import config
except ImportError:
    class config:
        PHONE_NUMBER = '2348057097153'
        CALLMEBOT_API_KEY = 'YOUR_API_KEY_HERE'
        TELEGRAM_BOT_TOKEN = 'YOUR_TELEGRAM_BOT_TOKEN_HERE'
        TELEGRAM_CHAT_ID = 'YOUR_TELEGRAM_CHAT_ID_HERE'

def send_telegram_message(message: str) -> bool:
    bot_token = getattr(config, 'TELEGRAM_BOT_TOKEN', '').strip()
    chat_id = getattr(config, 'TELEGRAM_CHAT_ID', '').strip()

    if not bot_token or not chat_id or bot_token == 'YOUR_TELEGRAM_BOT_TOKEN_HERE' or chat_id == 'YOUR_TELEGRAM_CHAT_ID_HERE':
        print(f"[Telegram Offline Mode] Message content:\n{message}")
        print("[Notice] Telegram notification skipped because TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not configured in config.py")
        return False

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        # Try markdown first
        response = requests.post(url, json={'chat_id': chat_id, 'text': message, 'parse_mode': 'Markdown'}, timeout=15)
        if response.status_code == 200:
            print(f"[Telegram] Message successfully sent to chat {chat_id}")
            return True
        # If markdown fails, retry as plain text
        print(f"[Telegram] Markdown failed, retrying as plain text...")
        response = requests.post(url, json={'chat_id': chat_id, 'text': message}, timeout=15)
        if response.status_code == 200:
            print(f"[Telegram] Message sent as plain text to chat {chat_id}")
            return True
        else:
            print(f"[Telegram Error] API returned status {response.status_code}: {response.text}")
            return False
    except Exception as e:
        print(f"[Telegram Error] Failed to connect to Telegram API: {e}")
        return False

def send_whatsapp_message(message: str) -> bool:
    phone = getattr(config, 'PHONE_NUMBER', '').strip()
    apikey = getattr(config, 'CALLMEBOT_API_KEY', '').strip()

    if not phone or not apikey or apikey == 'YOUR_API_KEY_HERE':
        print("[WhatsApp] CallMeBot not configured, sending via Telegram instead...")
        return send_telegram_message(message)

    clean_phone = phone.replace('+', '').replace(' ', '').strip()
    encoded_message = urllib.parse.quote_plus(message)
    url = f"https://api.callmebot.com/whatsapp.php?phone={clean_phone}&text={encoded_message}&apikey={apikey}"

    try:
        response = requests.get(url, timeout=15)
        if response.status_code == 200:
            print(f"[WhatsApp] Message successfully sent to {clean_phone}")
            return True
        else:
            print(f"[WhatsApp Error] CallMeBot API returned status {response.status_code}: {response.text}")
            print("[WhatsApp] Trying Telegram as fallback...")
            return send_telegram_message(message)
    except Exception as e:
        print(f"[WhatsApp Error] Failed to connect to CallMeBot: {e}")
        print("[WhatsApp] Trying Telegram as fallback...")
        return send_telegram_message(message)

def send_notification(message: str) -> bool:
    """Primary notification channel: Telegram. Falls back to WhatsApp if Telegram fails."""
    success = send_telegram_message(message)
    if not success:
        print("[Notification] Telegram failed, trying WhatsApp as fallback...")
        return send_whatsapp_message(message)
    return success

if __name__ == "__main__":
    send_notification("Hello from saint obi! This is a test message.")
