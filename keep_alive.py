import logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')

import time, sys
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from webdriver_manager.chrome import ChromeDriverManager

DATA_DIR = r"E:\New folder\AI agency tool kit\nifty-predictor\wa_session"

opts = Options()
opts.add_argument(f"--user-data-dir={DATA_DIR}")
opts.add_argument("--no-sandbox")
opts.add_argument("--disable-dev-shm-usage")
opts.add_argument("--remote-debugging-port=0")
opts.add_argument("--window-size=500,750")
opts.add_experimental_option("excludeSwitches", ["enable-automation"])
opts.add_experimental_option("useAutomationExtension", False)

logging.info("Starting Chrome...")
driver = webdriver.Chrome(
    service=Service(ChromeDriverManager().install()),
    options=opts,
)
logging.info("Loading WhatsApp Web...")
driver.get("https://web.whatsapp.com")
logging.info("Chrome open - QR code dikh raha hoga. Phone se scan karo.")
logging.info("Scan karne ke baad is window ko close kar dena (Ctrl+C ya close button)")
try:
    while True:
        time.sleep(10)
except KeyboardInterrupt:
    pass
finally:
    driver.quit()
