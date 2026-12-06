import requests
from datetime import datetime
from typing import Optional

import i18n

# Yahoo Finance API settings
YAHOO_CHART_URLS = [
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
    "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}",
]

YAHOO_QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote?symbols={symbol}"

# Stronger browser-mimicking headers
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Cache-Control": "max-age=0",
    "Upgrade-Insecure-Requests": "1"
}

SUPPORTED_PERIODS = ["1d", "5d", "1mo", "3mo", "6mo", "1y", "5y"]

PERIOD_DESCRIPTIONS = {
    "1d": "1일", "5d": "5일", "1mo": "1개월", "3mo": "3개월", "6mo": "6개월", "1y": "1년", "5y": "5년",
}

def get_stock_price(symbol: str, period: str = "5d") -> dict:
    """지정 주식의 주가 정보를 조회하는 메인 인터페이스입니다."""
    if period not in SUPPORTED_PERIODS:
        return {
            "error": i18n.localize(f"지원하지 않는 기간입니다. 지원 기간: {', '.join(SUPPORTED_PERIODS)}", f"Unsupported period. Supported periods: {', '.join(SUPPORTED_PERIODS)}"),
            "symbol": symbol.upper(),
        }
    return get_stock_info(symbol, period)

def get_stock_info(symbol: str, period: str = "5d") -> dict:
    """Yahoo Finance API를 통해 주가 정보를 조회합니다."""
    symbol = symbol.upper().strip()

    # First attempt: Chart API (detailed data)
    chart_result = _fetch_chart_data(symbol, period)
    if chart_result and "error" not in chart_result:
        chart_result["source"] = "yahoo-finance"
        return chart_result

    # Second attempt: Quote API (current price fallback)
    quote_result = _fetch_quote_data(symbol)
    if quote_result and "error" not in quote_result:
        return {
            "symbol": symbol,
            "current_price": quote_result.get("current_price"),
            "currency": quote_result.get("currency", "USD"),
            "period": period,
            "price_change": quote_result.get("price_change", 0.0),
            "price_change_percent": quote_result.get("price_change_percent", 0.0),
            "period_high": quote_result.get("day_high"),
            "period_low": quote_result.get("day_low"),
            "open_price": quote_result.get("open_price"),
            "timestamps": [],
            "prices": [],
            "source": "yahoo-finance",
        }

    return {
        "error": i18n.localize("주식 데이터를 가져오는데 실패했습니다. 심볼을 확인해 주세요.", "Failed to fetch stock data. Please check the symbol."),
        "symbol": symbol,
    }

def _get_interval(period: str) -> str:
    interval_map = {
        "1d": "5m", "5d": "30m", "1mo": "1d", "3mo": "1d", "6mo": "1d", "1y": "1wk", "5y": "1mo",
    }
    return interval_map.get(period, "1d")

def _fetch_chart_data(symbol: str, period: str) -> Optional[dict]:
    interval = _get_interval(period)

    for url_template in YAHOO_CHART_URLS:
        try:
            response = requests.get(
                url_template.format(symbol=symbol),
                params={"range": period, "interval": interval},
                headers=HEADERS,
                timeout=10,
            )
            if response.status_code != 200:
                continue
                
            data = response.json()
            result = _parse_chart_data(data, symbol, period)
            if result:
                return result

        except Exception as e:
            print(f"[DEBUG] Chart API Error for {symbol}: {e}")
            continue
    return None

def _parse_chart_data(data: dict, symbol: str, period: str) -> Optional[dict]:
    try:
        chart_root = data.get("chart", {})
        if chart_root.get("error"):
            return None
            
        results = chart_root.get("result", [])
        if not results:
            return None

        res = results[0]
        meta = res.get("meta", {})
        timestamps = res.get("timestamp", [])
        indicators = res.get("indicators", {}).get("quote", [{}])[0]

        closes = indicators.get("close", [])
        if not closes or not any(c is not None for c in closes):
            return None

        # Filter valid (non-None) data
        valid_data = [(ts, c, h, l, o) for ts, c, h, l, o in zip(
            timestamps, closes, indicators.get("high", []), 
            indicators.get("low", []), indicators.get("open", [])
        ) if c is not None]

        if not valid_data:
            return None

        v_timestamps, v_closes, v_highs, v_lows, v_opens = zip(*valid_data)

        # Current price determination logic (meta info first, else last close)
        current_price = meta.get("regularMarketPrice")
        if current_price is None:
            current_price = v_closes[-1]

        first_price = v_opens[0] if v_opens[0] is not None else v_closes[0]
        last_price = v_closes[-1]

        price_change = round(last_price - first_price, 4)
        price_change_percent = round((price_change / first_price) * 100, 2) if first_price else 0.0

        return {
            "symbol": symbol,
            "current_price": current_price,
            "currency": meta.get("currency", "USD"),
            "period": period,
            "price_change": price_change,
            "price_change_percent": price_change_percent,
            "period_high": max(h for h in v_highs if h is not None),
            "period_low": min(l for l in v_lows if l is not None),
            "open_price": first_price,
            "timestamps": [datetime.fromtimestamp(ts).strftime("%Y-%m-%d") for ts in v_timestamps],
            "prices": list(v_closes),
        }
    except Exception as e:
        print(f"[DEBUG] Parsing Error: {e}")
        return None

def _fetch_quote_data(symbol: str) -> Optional[dict]:
    try:
        response = requests.get(
            YAHOO_QUOTE_URL.format(symbol=symbol),
            headers=HEADERS,
            timeout=10,
        )
        data = response.json()
        quote_list = data.get("quoteResponse", {}).get("result", [])
        if not quote_list:
            return None

        quote = quote_list[0]
        current_price = quote.get("regularMarketPrice")
        if current_price is None:
            return None

        prev_close = quote.get("regularMarketPreviousClose", current_price)
        price_change = current_price - prev_close
        
        return {
            "current_price": current_price,
            "currency": quote.get("currency", "USD"),
            "open_price": quote.get("regularMarketOpen"),
            "day_high": quote.get("regularMarketDayHigh"),
            "day_low": quote.get("regularMarketDayLow"),
            "price_change": round(price_change, 4),
            "price_change_percent": round((price_change / prev_close) * 100, 2) if prev_close else 0.0,
        }
    except:
        return None

# Test code
if __name__ == "__main__":
    print(get_stock_price("AAPL", "5d"))
    print(get_stock_price("005930.KS", "1mo"))