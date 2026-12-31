"""
메인 데이터 수집 스크립트

GitHub Actions 또는 로컬에서 실행하여 KRX 데이터를 수집하고 CSV로 저장합니다.

사용법:
    python main.py                    # 전체 수집
    python main.py --only listing     # listing만 수집
    python main.py --only snap        # snap만 수집
    python main.py --only index       # index만 수집
    python main.py --only kq-yearly   # KQ11 연도별 수집 (히스토리)
    python main.py --start 2026-12-16 --end 2026-12-18 --force  # 과거 파일 덮어쓰기

날짜를 지정하지 않으면 오늘 데이터와 함께 최근 거래일의 시세를 확정값으로 다시 수집합니다.
"""
import argparse
import logging
import sys
import time
from datetime import date, timedelta

import pandas as pd

from config import (
    DATA_ROOT,
    FORCE_LISTING_MARKETS,
    INDEX_SYMBOLS,
    KRX_INDEX_SYMBOLS,
    LISTING_MARKETS,
    REFRESH_TRADE_DAYS,
    REQUEST_DELAY,
    SNAP_TICKERS,
    YEARLY_INDEX_SYMBOLS,
)
from collectors import (
    collect_index,
    collect_index_list,
    collect_krx_index,
    collect_listing_delisting,
    collect_listing_desc,
    collect_listing_marcap,
    collect_snap,
    get_recent_kospi_closes,
)
from krx_session import KrxAccessDenied
from storage import (
    get_csv_path,
    is_final_listing,
    normalize_sub_name,
    save_csv,
    save_csv_by_day,
    save_csv_by_year,
)

# ── 로깅 설정 ──
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def collect_historical_yearly_indices() -> bool:
    """특정 지수의 연도별 데이터 수집 (예: KQ11, KRX-INDEX:1001 1995-05-01 ~)"""
    current_year = date.today().year
    success = True
    
    for symbol in YEARLY_INDEX_SYMBOLS:
        try:
            # 기본 시작일 설정
            if symbol == "KS200":
                start_date_str = "1990-01-01"
            elif symbol in ("KQ11", "KS11", "KRX-DELISTING"):
                start_date_str = "1995-05-01"
            else:
                start_date_str = "2000-01-01"
            
            # 저장 폴더 결정
            sub = f"year_{normalize_sub_name(symbol)}"
                
            # ── 기존 파일 확인하여 수집 시작일 조정 (SKIP logic) ──
            target_dir = DATA_ROOT / "index" / sub
            if target_dir.exists():
                existing_years = sorted([
                    int(p.stem) for p in target_dir.glob("*.csv") 
                    if p.stem.isdigit()
                ])
                # 오늘 연도가 아닌(과거) 연도 중 가장 최근 연도
                past_years = [y for y in existing_years if y < current_year]
                if past_years:
                    last_year = past_years[-1]
                    # 다음 해 1월 1일부터 수집하도록 조정
                    adjusted_start = f"{last_year + 1}-01-01"
                    if adjusted_start > start_date_str:
                        start_date_str = adjusted_start
                        logger.info("[%s] 과거 데이터 존재(최종:%d년) -> 수집 시작일 조정: %s", 
                                    symbol, last_year, start_date_str)

            # 수집 기간이 이미 오늘을 넘었으면 스킵
            if start_date_str > date.today().isoformat():
                logger.info("[%s] 모든 데이터가 최신입니다. 수집을 건너뜁니다.", symbol)
                continue

            logger.info("[%s] 수집 시작 (%s ~) -> %s", symbol, start_date_str, sub)
            
            if symbol.startswith("KRX-INDEX:"):
                df = collect_krx_index(symbol, start_date_str)
            else:
                df = collect_index(symbol, start_date_str)
                
            if not df.empty:
                logger.info("[%s] %d 건 수집 완료", symbol, len(df))
                save_csv_by_year(df, "index", sub)
            time.sleep(REQUEST_DELAY)
        except Exception as e:
            logger.error("yearly_index/%s 수집 실패: %s", symbol, e, exc_info=True)
            success = False
    return success


def collect_all_listings(start_str: str, end_str: str | None = None, force: bool = False) -> bool:
    """StockListing 계열 수집 (기간별 수집)"""
    start_dt = date.fromisoformat(start_str)
    end_dt = date.fromisoformat(end_str) if end_str else start_dt
    today_dt = date.today()
    success = True

    # 1960년부터 누적되는 DELISTING 데이터 메모리 캐시 (세션 내 반복 호출 방지)
    cached_delisting_df = None

    current_dt = start_dt
    while current_dt <= end_dt:
        logger.info("── listing 계열 수집 (기준일: %s) ──", current_dt.isoformat())
        for market in LISTING_MARKETS:
            sub = normalize_sub_name(market)
            target_path = get_csv_path("listing", sub, current_dt)
            overwrite = force and market in FORCE_LISTING_MARKETS

            # 이미 과거 데이터 파일이 존재하면 API 호출 및 딜레이 자체를 건너뜀 (대폭 최적화)
            if current_dt != today_dt and target_path.exists() and not overwrite:
                logger.info("listing/%s: 과거 데이터 존재 → 수집 건너뜀 (%s)", market, target_path.name)
                continue

            try:
                if market == "KRX-DELISTING":
                    if cached_delisting_df is None:
                        # 오늘 또는 대상 기간 끝까지 한 번만 수집
                        cached_delisting_df = collect_listing_delisting(end=end_dt.isoformat())
                    # 해당 기준일까지 폐지된 종목 필터링
                    df = cached_delisting_df[cached_delisting_df["DelistingDate"] <= pd.to_datetime(current_dt)].copy()
                elif market == "KRX-DESC":
                    df = collect_listing_desc("KRX", target_date=current_dt)
                else:
                    df = collect_listing_marcap(market, target_date=current_dt)
                save_csv(df, "listing", sub, current_dt, force=overwrite)
                time.sleep(REQUEST_DELAY)
            except Exception as e:
                logger.error("listing/%s 수집 실패 (기준일 %s): %s", market, current_dt.isoformat(), e, exc_info=True)
                success = False
        current_dt += timedelta(days=1)
    return success


def collect_all_indices(start_str: str, end_str: str | None = None, force: bool = False) -> bool:
    """DataReader 지수 계열 수집 (기간별 분할 저장)"""
    is_single_day = (end_str is None) or (start_str == end_str)
    success = True
    
    for symbol in INDEX_SYMBOLS:
        try:
            sub = normalize_sub_name(symbol)
            df = collect_index(symbol, start_str, end_str)
            if df.empty and is_single_day:
                save_csv(df, "index", sub, date.fromisoformat(start_str), force=force)
            else:
                save_csv_by_day(df, "index", sub, force=force)
            time.sleep(REQUEST_DELAY)
        except Exception as e:
            logger.error("index/%s 수집 실패: %s", symbol, e, exc_info=True)
            success = False

    for symbol in KRX_INDEX_SYMBOLS:
        try:
            sub = normalize_sub_name(symbol)
            df = collect_krx_index(symbol, start_str, end_str)
            if df.empty and is_single_day:
                save_csv(df, "index", sub, date.fromisoformat(start_str), force=force)
            else:
                save_csv_by_day(df, "index", sub, force=force)
            time.sleep(REQUEST_DELAY)
        except Exception as e:
            logger.error("index/%s 수집 실패: %s", symbol, e, exc_info=True)
            success = False
    return success


def collect_all_snaps(start_str: str, end_str: str | None = None, force: bool = False) -> bool:
    """SnapDataReader 계열 수집 (기간별 분할 저장)"""
    start_dt = date.fromisoformat(start_str)
    end_dt = date.fromisoformat(end_str) if end_str else start_dt
    today_dt = date.today()
    success = True

    current_dt = start_dt
    while current_dt <= end_dt:
        # ── 지수목록 수집 (index_list) ──
        sub = "index_list"
        target_path = get_csv_path("snap", sub, current_dt)
        if current_dt != today_dt and target_path.exists():
            pass  # 이미 존재하면 스킵
        else:
            try:
                df = collect_index_list()
                save_csv(df, "snap", sub, current_dt)
                time.sleep(REQUEST_DELAY)
            except Exception as e:
                logger.error("snap/index_list 수집 실패 (기준일 %s): %s", current_dt.isoformat(), e, exc_info=True)
                success = False

        for ticker in SNAP_TICKERS:
            sub = normalize_sub_name(ticker)
            target_path = get_csv_path("snap", sub, current_dt)
            if current_dt != today_dt and target_path.exists() and not force:
                continue
            try:
                df = collect_snap(ticker, dt=current_dt)
                save_csv(df, "snap", sub, current_dt, force=force)
                time.sleep(REQUEST_DELAY)
            except Exception as e:
                logger.error("snap/%s 수집 실패 (기준일 %s): %s", ticker, current_dt.isoformat(), e, exc_info=True)
                success = False
        current_dt += timedelta(days=1)

    return success


def is_final_day(day: date, kospi_close: float) -> bool:
    """저장된 day의 시세가 빠짐없이 확정값인지 확인 (kospi_close: 확정된 KOSPI 종가)"""
    listings = [get_csv_path("listing", normalize_sub_name(m), day) for m in FORCE_LISTING_MARKETS]
    if not all(is_final_listing(path) for path in listings):
        return False

    others = [get_csv_path("index", normalize_sub_name(s), day) for s in INDEX_SYMBOLS + KRX_INDEX_SYMBOLS]
    others += [get_csv_path("snap", normalize_sub_name(t), day) for t in SNAP_TICKERS]
    if not all(path.exists() and "Close" in (df := pd.read_csv(path)) and len(df) for path in others):
        return False

    # 장중에 받은 파일은 KOSPI 지수가 확정 종가와 다름
    saved = pd.read_csv(get_csv_path("index", "ks11", day))["Close"].iloc[-1]
    return abs(saved - kospi_close) < 0.005


def refresh_recent_trade_dates(only: str | None = None) -> bool:
    """
    최근 거래일의 시세를 확정값으로 다시 수집

    당일 마지막 수집이 장중이거나 시간외 거래 중이었다면 잠정값이 남아 있으므로
    직전 거래일은 항상 다시 받습니다. 그 이전 거래일은 전체 수집일 때만 점검하여
    시세가 비었거나 확정값이 아닌 날만 다시 받습니다.
    """
    today = date.today()
    try:
        closes = get_recent_kospi_closes(today, REFRESH_TRADE_DAYS)
    except Exception as e:
        logger.error("최근 거래일 조회 실패: %s", e, exc_info=True)
        return False
    if not closes:
        logger.error("최근 거래일을 찾을 수 없음")
        return False
    time.sleep(REQUEST_DELAY)

    prev, *earlier = closes
    targets = [prev]
    if only is None:
        for d in earlier:
            try:
                final = is_final_day(d, closes[d])
            except ValueError as e:  # 읽을 수 없는 CSV
                logger.warning("저장된 시세 확인 실패 (%s): %s", d.isoformat(), e)
                final = False
            if not final:
                targets.append(d)

    success = True
    for target in targets:
        day = target.isoformat()
        logger.info("── 최근 거래일(%s) 재수집 시작 ──", day)
        if only in (None, "listing"):
            success = collect_all_listings(day, day, force=True) and success
        if only in (None, "index"):
            success = collect_all_indices(day, day, force=True) and success
        if only in (None, "snap"):
            success = collect_all_snaps(day, day, force=True) and success

    # 해가 바뀐 직후에는 지난해 연도별 파일도 마지막 거래일까지 확정
    past_years = {d.year for d in targets if d.year < today.year}
    if only is None and past_years:
        year = max(past_years)
        for symbol in YEARLY_INDEX_SYMBOLS:
            try:
                df = collect_index(symbol, f"{year}-01-01", f"{year}-12-31")
                save_csv_by_year(df, "index", f"year_{normalize_sub_name(symbol)}", force=True)
                time.sleep(REQUEST_DELAY)
            except Exception as e:
                logger.error("yearly_index/%s 재수집 실패: %s", symbol, e, exc_info=True)
                success = False
    return success


def main():
    parser = argparse.ArgumentParser(description="KRX 데이터 수집기")
    parser.add_argument(
        "--only",
        choices=["listing", "index", "snap", "kq-yearly"],
        help="특정 카테고리만 수집",
    )
    parser.add_argument("--start", help="시작일 (YYYY-MM-DD), 기본값: 오늘")
    parser.add_argument("--end", help="종료일 (YYYY-MM-DD), 기본값: 오늘")
    parser.add_argument(
        "--force",
        action="store_true",
        help="과거 시세 파일이 있어도 다시 수집해 덮어쓰기 (--start 필요)",
    )

    args = parser.parse_args()
    if args.force and not args.start:
        parser.error("--force 는 --start 와 함께 사용해야 합니다")
    if args.force and args.only == "kq-yearly":
        parser.error("--force 는 --only kq-yearly 와 함께 사용할 수 없습니다")

    today = date.today()
    start_str = args.start or today.isoformat()
    end_str = args.end or today.isoformat()
    target_date = date.fromisoformat(start_str)

    logger.info("=" * 60)
    logger.info("KRX 데이터 수집 시작: %s ~ %s", start_str, end_str)
    logger.info("=" * 60)

    all_success = True

    # ── 최근 거래일 재수집 (날짜를 지정하지 않은 정기 실행에서만) ──
    # 실패해도 오늘 데이터는 커밋되도록 종료 코드에는 반영하지 않음 (다음 실행에서 재시도)
    if not args.start and not args.end and args.only != "kq-yearly":
        if not refresh_recent_trade_dates(args.only):
            logger.error("최근 거래일 재수집 중 일부 항목 실패 → 오늘 데이터 수집은 계속")

    # ── 수집 실행 ──
    if args.only == "listing":
        all_success = collect_all_listings(start_str, end_str, args.force) and all_success
    elif args.only == "index":
        all_success = collect_all_indices(start_str, end_str, args.force) and all_success
    elif args.only == "snap":
        all_success = collect_all_snaps(start_str, end_str, args.force) and all_success
    elif args.only == "kq-yearly":
        all_success = collect_historical_yearly_indices() and all_success
    elif not args.only:
        logger.info("── listing 계열 수집 시작 ──")
        all_success = collect_all_listings(start_str, end_str, args.force) and all_success
        logger.info("── index 계열 수집 시작 ──")
        all_success = collect_all_indices(start_str, end_str, args.force) and all_success
        logger.info("── snap 계열 수집 시작 ──")
        all_success = collect_all_snaps(start_str, end_str, args.force) and all_success
        logger.info("── year 계열(연도별 누적) 수집 시작 ──")
        all_success = collect_historical_yearly_indices() and all_success

    logger.info("=" * 60)
    if not all_success:
        logger.error("데이터 수집 중 일부 항목 실패")
        sys.exit(1)
    logger.info("수집 완료")
    logger.info("=" * 60)



if __name__ == "__main__":
    try:
        main()
    except KrxAccessDenied as e:
        logger.critical("%s → 요청을 더 보내지 않고 수집 중단", e)
        sys.exit(1)
