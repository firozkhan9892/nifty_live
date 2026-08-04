import logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')

import time, sys, ctypes
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from webdriver_manager.chrome import ChromeDriverManager

# Windows API to bring window to foreground
SW_RESTORE = 9
SW_SHOW = 5
user32 = ctypes.windll.user32

DATA_DIR = r"E:\New folder\AI agency tool kit\nifty-predictor\wa_session"

opts = Options()
opts.add_argument(f"--user-data-dir={DATA_DIR}")
opts.add_argument("--no-sandbox")
opts.add_argument("--disable-dev-shm-usage")
opts.add_argument("--disable-gpu")
opts.add_argument("--window-size=600,800")
opts.add_argument("--start-maximized")
opts.add_experimental_option("excludeSwitches", ["enable-automation"])
opts.add_experimental_option("useAutomationExtension", False)

logging.info("Starting Chrome...")
driver = webdriver.Chrome(
    service=Service(ChromeDriverManager().install()),
    options=opts,
)
driver.get("https://web.whatsapp.com")

# Bring window to front
try:
    hwnd = driver.current_window_handle
    # Can't get HWND from selenium directly, try alternative
    user32.ShowWindow(user32.FindWindowW(None, "WhatsApp - Google Chrome"), SW_RESTORE)
except:
    pass

logging.info("=" * 50)
logging.info("WhatsApp Web OPEN hai! QR code dikhega.")
logging.info("Phone: WhatsApp > Linked Devices > Link a Device")
logging.info("Scan karo! 2 minute ka time hai.")
logging.info("=" * 50)

connected = False
for i in range(120):
    time.sleep(1)
    try:
        driver.find_element(By.XPATH, '//div[@contenteditable="true"]')
        connected = True
        logging.info("WhatsApp Connected! ✅")
        break
    except:
        pass
    if i == 0:
        logging.info("QR code dikh raha hai? Scan karo...")

if not connected:
    logging.warning("Time over. QR scan nahi hua?")
    driver.quit()
    sys.exit(1)

logging.info("Sending test message...")
to_number = "919664302365"
search_box = WebDriverWait(driver, 10).until(
    EC.element_to_be_clickable((By.XPATH, '//div[@contenteditable="true"]'))
)
search_box.click()
search_box.clear()
search_box.send_keys(to_number)
time.sleep(2)
search_box.send_keys(Keys.ENTER)
time.sleep(3)

try:
    msg_box = WebDriverWait(driver, 10).until(
        EC.element_to_be_clickable((By.XPATH, '//div[@contenteditable="true"][@data-tab="10"]'))
    )
except:
    msg_box = WebDriverWait(driver, 10).until(
        EC.element_to_be_clickable((By.XPATH, '//div[@contenteditable="true"]'))
    )
msg_box.click()
time.sleep(0.5)

msg = "✅ Nifty Predictor Bot connected successfully!\nBot is ready to send Nifty 50 trading signals."
for line in msg.split("\n"):
    msg_box.send_keys(line)
    msg_box.send_keys(Keys.SHIFT + Keys.ENTER)
    time.sleep(0.1)
msg_box.send_keys(Keys.ENTER)

logging.info("Message sent successfully! 🎉")
time.sleep(2)
driver.quit()
