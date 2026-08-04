import logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')

import time, sys, os
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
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
opts.add_argument("--disable-gpu")
opts.add_argument("--window-size=600,800")
opts.add_experimental_option("excludeSwitches", ["enable-automation"])
opts.add_experimental_option("useAutomationExtension", False)

logging.info("Starting Chrome...")
driver = webdriver.Chrome(
    service=Service(ChromeDriverManager().install()),
    options=opts,
)
driver.get("https://web.whatsapp.com")

logging.info("=" * 50)
logging.info("WhatsApp Web OPEN hai! QR code dikhega.")
logging.info("Phone: WhatsApp > Linked Devices > Link a Device")
logging.info("Scan karo - main wait karunga!")
logging.info("=" * 50)

# Wait indefinitely for QR scan
while True:
    try:
        driver.find_element(By.XPATH, '//div[@contenteditable="true"]')
        logging.info("WhatsApp Connected! ✅")
        break
    except:
        time.sleep(2)

logging.info("Sending test message...")
to_number = "919664302365"
search_box = WebDriverWait(driver, 10).until(
    EC.element_to_be_clickable((By.XPATH, '//div[@contenteditable="true"]'))
)
search_box.click()
search_box.clear()
# Type slowly
for ch in to_number:
    search_box.send_keys(ch)
    time.sleep(0.05)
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

logging.info("Message sent! 🎉")
logging.info("Chrome will close in 5 seconds...")
time.sleep(5)
driver.quit()
