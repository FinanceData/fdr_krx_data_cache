import logging
from datetime import date
from collectors import collect_index_list
from storage import save_csv

logging.basicConfig(level=logging.INFO)

df = collect_index_list()
print(f"Collected {len(df)} rows")
path = save_csv(df, "snap", "index_list", date.today())
print(f"Saved to {path}")
