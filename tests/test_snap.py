import json
from api_server import get_merchant_snapshot
try:
    print(json.dumps(get_merchant_snapshot("SP0000000005346", 60)))
except Exception as e:
    import traceback
    traceback.print_exc()
