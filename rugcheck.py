from net import get_json

URL = "https://api.rugcheck.xyz/v1/tokens/{}/report"


def ambil_laporan(mint):
    return get_json(URL.format(mint))
