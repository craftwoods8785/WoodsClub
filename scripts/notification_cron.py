import logging
import sys

from database.core import init_db
from website.notifications import run_daily_automations

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

if __name__ == "__main__":
    try:
        init_db()
        created = run_daily_automations()
        print(f"WoodsClub notification automation complete: {created} notification(s) created.")
    except Exception:
        logging.exception("WoodsClub notification automation failed")
        sys.exit(1)
