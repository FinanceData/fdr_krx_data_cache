import sys
import logging
from main import collect_historical_yearly_indices

# Set up logging to stdout
logging.basicConfig(level=logging.INFO, stream=sys.stdout)

collect_historical_yearly_indices()
print("Collection done")
