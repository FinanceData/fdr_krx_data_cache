"""
KRX data.krx.co.kr 요청에 공용으로 쓰는 세션

2026-12-25부터 KRX 통계 조회에 로그인이 필요 없으므로 인증 과정은 없습니다.
"""
from urllib.parse import urlsplit

import requests

from config import KRX_HEADERS

_KRX_HOST = "data.krx.co.kr"
# 접속을 거부할 때 데이터 대신 오는 HTML 페이지의 문구
_DENIED_MARKERS = ("Access Denied".encode(), "KDM 이용 제한 안내".encode())


class KrxAccessDenied(BaseException):
    """
    KRX가 이 IP의 접속을 거부한 상태

    거부된 뒤에는 요청을 더 보내지 않아야 하므로, 항목별 `except Exception`에
    잡히지 않고 실행 전체를 멈추도록 BaseException을 상속합니다.
    """


def _raise_if_denied(r: requests.Response, *args, **kwargs) -> None:
    if urlsplit(r.url).hostname != _KRX_HOST:
        return
    is_html = r.content.lstrip()[:1] == b"<"
    if r.status_code == 403 or (is_html and any(m in r.content for m in _DENIED_MARKERS)):
        raise KrxAccessDenied(f"KRX 접속 거부 (HTTP {r.status_code})")


session = requests.Session()
session.headers.update(KRX_HEADERS)
session.hooks["response"].append(_raise_if_denied)
