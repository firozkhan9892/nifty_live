import os
import time
import logging
try:
    import undetected_chromedriver as uc
except ImportError:
    uc = None
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

logger = logging.getLogger(__name__)

DATA_DIR = os.path.join(os.path.dirname(__file__), "wa_session")
_DRIVER = None

def init_driver():
    global _DRIVER
    if _DRIVER is not None:
        return _DRIVER
    opts = uc.ChromeOptions()
    opts.add_argument(f"--user-data-dir={DATA_DIR}")
    opts.add_argument("--window-size=500,750")
    opts.add_argument("--no-first-run")
    is_first_run = not os.path.exists(os.path.join(DATA_DIR, "Default"))
    _DRIVER = uc.Chrome(options=opts, no_sandbox=True)
    _DRIVER.get("https://web.whatsapp.com")
    if is_first_run:
        logger.info("=" * 50)
        logger.info("WAIT! WhatsApp Web opened in browser.")
        logger.info("SCAN the QR code with your phone.")
        logger.info("After scanning, this will auto-detect.")
        logger.info("=" * 50)
        try:
            WebDriverWait(_DRIVER, 120).until(
                EC.presence_of_element_located((By.XPATH, '//div[@contenteditable="true"]'))
            )
            logger.info("WhatsApp Web connected!")
        except:
            logger.warning("QR scan timeout - check if already connected")
    else:
        time.sleep(5)
        try:
            WebDriverWait(_DRIVER, 30).until(
                EC.presence_of_element_located((By.XPATH, '//div[@contenteditable="true"]'))
            )
            logger.info("WhatsApp Web session loaded")
        except:
            logger.warning("Session might be expired - new QR may appear")
    return _DRIVER

def send_message(to_number, message):
    global _DRIVER
    try:
        driver = init_driver()
        search_xpath = '//div[@contenteditable="true"][@data-tab="3"]'
        try:
            search_box = WebDriverWait(driver, 15).until(
                EC.element_to_be_clickable((By.XPATH, search_xpath))
            )
        except:
            search_xpath = '//div[@contenteditable="true"]'
            search_box = WebDriverWait(driver, 15).until(
                EC.element_to_be_clickable((By.XPATH, search_xpath))
            )
        search_box.click()
        search_box.clear()
        search_box.send_keys(to_number)
        time.sleep(2)
        search_box.send_keys(Keys.ENTER)
        time.sleep(2)
        msg_xpath = '//div[@contenteditable="true"][@data-tab="10"]'
        try:
            msg_box = WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable((By.XPATH, msg_xpath))
            )
        except:
            msg_box = WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable((By.XPATH, '//div[@contenteditable="true"]'))
            )
        msg_box.click()
        time.sleep(0.5)
        for line in message.split("\n"):
            msg_box.send_keys(line)
            msg_box.send_keys(Keys.SHIFT + Keys.ENTER)
            time.sleep(0.1)
        msg_box.send_keys(Keys.ENTER)
        logger.info(f"WhatsApp Web sent to {to_number}")
        return True
    except Exception as e:
        logger.error(f"WhatsApp Web send failed: {e}")
        return False

def send_signal(config, signal_text):
    to_number = getattr(config, "WA_TO", None) or os.getenv("WA_WEB_TO")
    if not to_number:
        logger.warning("WA_TO not configured")
        return False
    return send_message(to_number, signal_text)

def close():
    global _DRIVER
    if _DRIVER:
        try:
            _DRIVER.quit()
        except:
            pass
        _DRIVER = None
