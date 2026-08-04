import logging, sys, time
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')

sys.stdout.reconfigure(line_buffering=True)

logging.info("Starting WhatsApp Web test...")
from whatsapp_web import init_driver, send_message, close

logging.info("Initializing Chrome driver...")
init_driver()
logging.info("Chrome opened! Navigating to WhatsApp Web...")

time.sleep(5)
logging.info("Trying to send message...")

result = send_message('919664302365', 'Hi! Bot test successful. Nifty predictor connected and ready. ✅')
logging.info(f"Send result: {result}")

time.sleep(2)
close()
logging.info("Done!")
