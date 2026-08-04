import os, sys, time
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from webdriver_manager.chrome import ChromeDriverManager

DATA_DIR = os.path.join(os.path.dirname(__file__), "wa_session")

opts = Options()
opts.add_argument(f"--user-data-dir={DATA_DIR}")
opts.add_argument("--no-sandbox")
opts.add_argument("--disable-dev-shm-usage")
opts.add_argument("--window-size=500,750")

driver = webdriver.Chrome(
    service=Service(ChromeDriverManager().install()),
    options=opts,
)
driver.get("https://web.whatsapp.com")

print("=" * 50)
print("WhatsApp Web opened in Chrome.")
print("Wait for QR code to appear.")
print("Scan with phone: WhatsApp > Linked Devices > Link a Device")
print("After connecting, come back here and press ENTER")
print("=" * 50)

input()

print("Session saved! You can close Chrome now.")
driver.quit()
