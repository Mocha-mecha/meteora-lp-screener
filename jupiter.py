import config
from net import get_json

URL = "https://api.jup.ag/tokens/v2/search"


def ambil_token(mint):
    headers = {"x-api-key": config.JUPITER_API_KEY} if config.JUPITER_API_KEY else None
    data = get_json(URL, params={"query": mint}, headers=headers)
    if not isinstance(data, list):
        return None
    return next((t for t in data if t.get("id") == mint), None)
