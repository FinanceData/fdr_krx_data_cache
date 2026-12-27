"""
KRX data.krx.co.kr 요청에 공용으로 쓰는 세션

2026-12-25부터 KRX 통계 조회에 로그인이 필요 없으므로 인증 과정은 없습니다.
"""
import requests

from config import KRX_HEADERS

session = requests.Session()
session.headers.update(KRX_HEADERS)
