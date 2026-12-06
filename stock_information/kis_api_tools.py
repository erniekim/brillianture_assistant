import json
import time
import os
import requests
from datetime import datetime
from typing import Dict, Any, Optional

import i18n


class KISTradingDirectClient:
    """한국투자증권 Open API REST 규격을 준수하는 파이썬 클라이언트"""

    URL_PROD = "https://openapi.koreainvestment.com:9443"      # live trading (port 9443)
    URL_DEMO = "https://openapivts.koreainvestment.com:29443"  # demo trading (port 29443)

    def __init__(self, 
                 app_key: str, 
                 app_secret: str, 
                 cano: str, 
                 acnt_prdt_cd: str = "01", 
                 is_demo: bool = True, 
                 min_delay_sec: float = 0.7):
        self.app_key = app_key
        self.app_secret = app_secret
        self.cano = cano
        self.acnt_prdt_cd = acnt_prdt_cd
        self.is_demo = is_demo
        self.base_url = self.URL_DEMO if is_demo else self.URL_PROD
        
        # Set token file name differently based on demo/real
        self.token_file = "kis_token_demo.json" if is_demo else "kis_token_real.json"
        
        self.min_delay_sec = min_delay_sec
        self.last_call_time = 0.0

        self.access_token: Optional[str] = None
        self.token_expired_at: float = 0.0

    def _apply_rate_limit(self):
        """API 초당 호출 제한을 준수하기 위한 인터벌 제어"""
        elapsed_time = time.time() - self.last_call_time
        if elapsed_time < self.min_delay_sec:
            time.sleep(self.min_delay_sec - elapsed_time)

    def _update_call_time(self):
        """호출 성공/실패 여부와 관계없이 마지막 호출 시각 갱신"""
        self.last_call_time = time.time()

    def _load_cached_token(self) -> bool:
        """파일에 저장된 유효한 토큰이 있는지 확인 후 불러오기"""
        if not os.path.exists(self.token_file):
            return False
        try:
            with open(self.token_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                
            token_expired_at = float(data.get("token_expired_at", 0))
            # Reuse file token until 10 minutes before expiry
            if time.time() < (token_expired_at - 600):
                self.access_token = data.get("access_token")
                self.token_expired_at = token_expired_at
                return True
        except Exception:
            pass
        return False

    def _save_token_to_file(self, token: str, expires_in: int):
        """새로 발급받은 토큰을 파일로 저장"""
        self.access_token = token
        self.token_expired_at = time.time() + expires_in
        
        data = {
            "access_token": token,
            "token_expired_at": self.token_expired_at
        }
        with open(self.token_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def get_access_token(self) -> str:
        """OAuth2 접근 토큰 발급 (캐시 우선 확인)"""
        # 1. Check valid token in memory
        if self.access_token and time.time() < (self.token_expired_at - 600):
            return self.access_token
            
        # 2. Check valid token in cache file
        if self._load_cached_token():
            return self.access_token

        # 3. Attempt to issue new token
        self._apply_rate_limit()
        url = f"{self.base_url}/oauth2/tokenP"
        headers = {"content-type": "application/json; charset=UTF-8"}
        body = {
            "grant_type": "client_credentials",
            "appkey": self.app_key,
            "appsecret": self.app_secret
        }

        res = requests.post(url, headers=headers, json=body, timeout=10)
        self._update_call_time()

        if res.status_code == 200:
            data = res.json()
            token = data.get("access_token")
            expires_in = int(data.get("expires_in", 86400))
            self._save_token_to_file(token, expires_in)
            return self.access_token
        else:
            # 4. Exception handling: retry file cache on token issuance failure (1-minute limit case)
            if self.token_file and os.path.exists(self.token_file):
                try:
                    with open(self.token_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if data.get("access_token"):
                            self.access_token = data.get("access_token")
                            return self.access_token
                except Exception:
                    pass
            raise Exception(i18n.localize(f"OAuth 토큰 발급 실패 [{res.status_code}]: {res.text}", f"Failed to issue OAuth token [{res.status_code}]: {res.text}"))

    def get_hashkey(self, body: Dict[str, Any]) -> str:
        """POST 요청 시 Hashkey 생성"""
        self._apply_rate_limit()
        url = f"{self.base_url}/uapi/hashkey"
        headers = {
            "content-type": "application/json; charset=UTF-8",
            "appkey": self.app_key,
            "appsecret": self.app_secret
        }

        res = requests.post(url, headers=headers, json=body, timeout=10)
        self._update_call_time()

        if res.status_code == 200:
            return res.json().get("HASH", "")
        else:
            raise Exception(i18n.localize(f"Hashkey 발급 실패 [{res.status_code}]: {res.text}", f"Failed to issue Hashkey [{res.status_code}]: {res.text}"))

    def _get_headers(self, tr_id: str, hashkey: Optional[str] = None) -> Dict[str, str]:
        """한국투자증권 API 표준 요청 헤더 생성"""
        token = self.get_access_token()
        headers = {
            "content-type": "application/json; charset=utf-8",
            "authorization": f"Bearer {token}",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "tr_id": tr_id,
            "custtype": "P"
        }
        if hashkey:
            headers["hashkey"] = hashkey
        return headers

    def _request(self, method: str, path: str, tr_id: str, params: Optional[Dict] = None, body: Optional[Dict] = None) -> Dict[str, Any]:
        """API 공통 전송 메서드"""
        self._apply_rate_limit()
        url = f"{self.base_url}{path}"
        
        try:
            token = self.get_access_token()
        except Exception as e:
            return {"error": i18n.localize(f"토큰 발급 실패: {str(e)}", f"Token issuance failed: {str(e)}"), "output": {}}

        hashkey = None
        if method.upper() == "POST" and body:
            try:
                hashkey = self.get_hashkey(body)
            except Exception as e:
                return {"error": i18n.localize(f"Hashkey 발급 실패: {str(e)}", f"Hashkey issuance failed: {str(e)}"), "output": {}}

        headers = {
            "content-type": "application/json; charset=utf-8",
            "authorization": f"Bearer {token}",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "tr_id": tr_id,
            "custtype": "P"
        }
        if hashkey:
            headers["hashkey"] = hashkey

        res = None
        try:
            if method.upper() == "GET":
                res = requests.get(url, headers=headers, params=params, timeout=10)
            else:
                res = requests.post(url, headers=headers, json=body, timeout=10)

            self._update_call_time()
            res_json = res.json()
            if res.status_code != 200:
                return {"error": i18n.localize(f"API 오류 [{res.status_code}]: {res_json}", f"API error [{res.status_code}]: {res_json}"), "output": {}}
            return res_json
        except Exception as e:
            self._update_call_time()
            status = res.status_code if res is not None else "No Status"
            body_text = res.text if res is not None else ""
            return {"error": i18n.localize(f"호출 예외 발생 [Status: {status}] | 예외: {str(e)} | 응답: {body_text}", f"Request exception [Status: {status}] | Exception: {str(e)} | Response: {body_text}"), "output": {}}

    # =========================================================================
    # Existing service API
    # =========================================================================

    def inquire_stock_price(self, stock_code: str) -> Dict[str, Any]:
        """[국내주식] 현재가 시세 조회"""
        formatted_code = str(stock_code).zfill(6)
        tr_id = "FHKST01010100"
        path = "/uapi/domestic-stock/v1/quotations/inquire-price"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": formatted_code
        }
        return self._request("GET", path, tr_id, params=params)

    def inquire_stock_balance(self, inqr_dvsn: str = "01") -> Dict[str, Any]:
        """[국내주식] 주식 잔고 및 평가 현황 조회"""
        tr_id = "VTTC8434R" if self.is_demo else "TTTC8434R"
        path = "/uapi/domestic-stock/v1/trading/inquire-balance"
        params = {
            "CANO": self.cano,
            "ACNT_PRDT_CD": self.acnt_prdt_cd,
            "AFHR_FLPR_YN": "N",
            "OFL_YN": "",
            "INQR_DVSN": inqr_dvsn,
            "UNPR_DVSN": "01",
            "FUND_STTL_ICLD_YN": "N",
            "FNCG_AMT_AUTO_RDPT_YN": "N",
            "PRCS_DVSN": "00",
            "CTX_AREA_FK100": "",
            "CTX_AREA_NK100": ""
        }
        return self._request("GET", path, tr_id, params=params)

    def inquire_daily_itemchartprice(self, 
                                     stock_code: str, 
                                     start_date: str, 
                                     end_date: str, 
                                     period_code: str = "D", 
                                     org_adj_prc: str = "0") -> Dict[str, Any]:
        """[국내주식] 기간별 시세/일봉 차트 조회"""
        formatted_code = str(stock_code).zfill(6)
        tr_id = "FHKST03010100"
        path = "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": formatted_code,
            "FID_INPUT_DATE_1": start_date,
            "FID_INPUT_DATE_2": end_date,
            "FID_PERIOD_DIV_CODE": period_code,
            "FID_ORG_ADJ_PRC": org_adj_prc
        }
        return self._request("GET", path, tr_id, params=params)

    def inquire_time_itemchartprice(self, stock_code: str, time_str: str = "153000") -> Dict[str, Any]:
        """[국내주식] 당일분봉/시간별 체결 시세 조회"""
        formatted_code = str(stock_code).zfill(6)
        tr_id = "FHKST03010200"
        path = "/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice"
        params = {
            "FID_ETC_CLS_CODE": "",
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": formatted_code,
            "FID_INPUT_HOUR_1": time_str,
            "FID_PW_DATA_INCU_YN": "N"
        }
        return self._request("GET", path, tr_id, params=params)

    def inquire_daily_ccld(self, 
                           start_date: str, 
                           end_date: str, 
                           ccld_dvsn: str = "00", 
                           inqr_dvsn: str = "00") -> Dict[str, Any]:
        """[국내주식] 일별 체결 내역 조회 (주문/체결 내역)"""
        tr_id = "VTTC8001R" if self.is_demo else "TTTC8001R"
        path = "/uapi/domestic-stock/v1/trading/inquire-daily-ccld"
        params = {
            "CANO": self.cano,
            "ACNT_PRDT_CD": self.acnt_prdt_cd,
            "INQR_STRT_DT": start_date,
            "INQR_END_DT": end_date,
            "SLL_BUY_DVSN_CD": "00",
            "INQR_DVSN": inqr_dvsn,
            "PDNO": "",
            "CCLD_DVSN": ccld_dvsn,
            "ORD_GNO_BRNO": "",
            "ODNO": "",
            "INQR_DVSN_3": "00",
            "INQR_DVSN_1": "",
            "CTX_AREA_FK100": "",
            "CTX_AREA_NK100": ""
        }
        return self._request("GET", path, tr_id, params=params)

    def inquire_psbl_order(self, 
                           stock_code: str, 
                           price: int, 
                           ord_dvsn: str = "00", 
                           buy_sell_dvsn: str = "02") -> Dict[str, Any]:
        """[국내주식] 매수/매도 가능 수량 및 금액 조회"""
        formatted_code = str(stock_code).zfill(6)
        tr_id = "VTTC8908R" if self.is_demo else "TTTC8908R"
        path = "/uapi/domestic-stock/v1/trading/inquire-psbl-order"
        params = {
            "CANO": self.cano,
            "ACNT_PRDT_CD": self.acnt_prdt_cd,
            "PDNO": formatted_code,
            "ORD_UNPR": str(price),
            "ORD_DVSN": ord_dvsn,
            "CORD_DVSN": buy_sell_dvsn,
            "CMA_EVLU_AMT_ICLD_YN": "N",
            "OVRS_ICLD_YN": "N"
        }
        return self._request("GET", path, tr_id, params=params)

    def order_cash(self, 
                   stock_code: str, 
                   qty: int, 
                   price: int = 0, 
                   buy_sell: str = "BUY", 
                   ord_dvsn: str = "00") -> Dict[str, Any]:
        """[국내주식] 현금 주문 (매수/매도)"""
        formatted_code = str(stock_code).zfill(6)
        is_buy = buy_sell.upper() == "BUY"

        if self.is_demo:
            tr_id = "VTTC0802U" if is_buy else "VTTC0801U"
        else:
            tr_id = "TTTC0802U" if is_buy else "TTTC0801U"

        path = "/uapi/domestic-stock/v1/trading/order-cash"
        order_price = "0" if ord_dvsn == "01" else str(price)

        body = {
            "CANO": self.cano,
            "ACNT_PRDT_CD": self.acnt_prdt_cd,
            "PDNO": formatted_code,
            "ORD_DVSN": ord_dvsn,
            "ORD_QTY": str(qty),
            "ORD_UNPR": order_price
        }
        
        return self._request("POST", path, tr_id, body=body)
    
    def inquire_stock_news_title(self, 
                           stock_code: str = "", 
                           search_date: str = "", 
                           search_time: str = "", 
                           keyword: str = "") -> Dict[str, Any]:
        """[국내주식] 뉴스 제목/기사 목록 조회"""
        if self.is_demo:
            return {"error": i18n.localize("뉴스 제목 조회는 모의투자 환경에서는 지원되지 않습니다.", "News title lookup is not supported in the demo trading environment.")}

        tr_id = "FHKST01011800"
        path = "/uapi/domestic-stock/v1/quotations/news-title"
        
        inqr_dvsn = "1" if stock_code else "0"
        formatted_code = str(stock_code).zfill(6) if stock_code else ""
        current_date = search_date if search_date else time.strftime("%Y%m%d")

        params = {
            "FID_NEWS_INQR_DVSN": inqr_dvsn,
            "FID_INPUT_ISCD": formatted_code,
            "FID_TITL_CNNT": keyword,
            "FID_INPUT_DATE_1": current_date,
            "FID_INPUT_HOUR_1": search_time
        }
        return self._request("GET", path, tr_id, params=params)

    def get_foreign_institution_total(self, 
                                      market_code: str = "0000", 
                                      div_cls: str = "0", 
                                      rank_sort: str = "0", 
                                      etc_cls: str = "0") -> Dict[str, Any]:
        """[국내주식] 기관 및 외국인 매매종목 가집계 조회"""
        if self.is_demo:
            return {"error": i18n.localize("외국인/기관 매매종목 가집계 API는 모의투자 환경에서 지원되지 않습니다.", "The foreign/institutional trading estimate API is not supported in the demo trading environment.")}

        tr_id = "FHPTJ04400000"
        path = "/uapi/domestic-stock/v1/quotations/foreign-institution-total"
        
        params = {
            "FID_COND_MRKT_DIV_CODE": "V",
            "FID_COND_SCR_DIV_CODE": "16449",
            "FID_INPUT_ISCD": market_code,
            "FID_DIV_CLS_CODE": div_cls,
            "FID_RANK_SORT_CLS_CODE": rank_sort,
            "FID_ETC_CLS_CODE": etc_cls
        }
        return self._request("GET", path, tr_id, params=params)

    # =========================================================================
    # [Value investing] Modified financial/metric APIs (4 types)
    # =========================================================================

    def inquire_financial_ratio(self, stock_code: str, div_cls: str = "0") -> Dict[str, Any]:
        """1. [국내주식] 재무비율 조회 (PER, PBR, ROE, ROA, EPS, BPS 등)"""
        if self.is_demo:
            return {"error": i18n.localize("재무비율 조회 API는 모의투자(VTS) 환경을 지원하지 않습니다. (실전투자 계좌 필요)", "The financial ratio API does not support the demo trading (VTS) environment. (A live trading account is required)")}

        formatted_code = str(stock_code).zfill(6)
        tr_id = "FHKST01010600"
        path = "/uapi/domestic-stock/v1/finance/financial-ratio"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": formatted_code,
            "FID_DIV_CLS_CODE": str(div_cls)
        }
        return self._request("GET", path, tr_id, params=params)

    def inquire_balance_sheet(self, stock_code: str, div_cls: str = "0") -> Dict[str, Any]:
        """2. [국내주식] 대차대조표 조회 (유동자산, 비유동자산, 부채총계, 자본총계 등)"""
        if self.is_demo:
            return {"error": i18n.localize("대차대조표 조회 API는 모의투자(VTS) 환경을 지원하지 않습니다. (실전투자 계좌 필요)", "The balance sheet API does not support the demo trading (VTS) environment. (A live trading account is required)")}

        formatted_code = str(stock_code).zfill(6)
        tr_id = "FHKST66430100"
        path = "/uapi/domestic-stock/v1/finance/balance-sheet"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": formatted_code,
            "FID_DIV_CLS_CODE": str(div_cls)
        }
        return self._request("GET", path, tr_id, params=params)

    def inquire_income_statement(self, stock_code: str, div_cls: str = "0") -> Dict[str, Any]:
        """3. [국내주식] 손익계산서 조회 (매출액, 영업이익, 당기순이익 등)"""
        if self.is_demo:
            return {"error": i18n.localize("손익계산서 조회 API는 모의투자(VTS) 환경을 지원하지 않습니다. (실전투자 계좌 필요)", "The income statement API does not support the demo trading (VTS) environment. (A live trading account is required)")}

        formatted_code = str(stock_code).zfill(6)
        tr_id = "FHKST66430200"
        path = "/uapi/domestic-stock/v1/finance/income-statement"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": formatted_code,
            "FID_DIV_CLS_CODE": str(div_cls)
        }
        return self._request("GET", path, tr_id, params=params)

    def inquire_dividend_info(self, stock_code: str, start_date: str = "", end_date: str = "") -> Dict[str, Any]:
        """4. [국내주식] 예탁원 배당상세 내역 조회"""
        if self.is_demo:
            return {"error": i18n.localize("배당정보 조회 API는 모의투자(VTS) 환경을 지원하지 않습니다. (실전투자 계좌 필요)", "The dividend information API does not support the demo trading (VTS) environment. (A live trading account is required)")}

        formatted_code = str(stock_code).zfill(6)
        tr_id = "HHKDB669102C0"
        path = "/uapi/domestic-stock/v1/ksdinfo/dividend"
        
        now = datetime.now()
        e_date = end_date if end_date else now.strftime("%Y%m%d")

        if start_date:
            s_date = start_date
        else:
            try:
                one_year_ago = now.replace(year=now.year - 1)
            except ValueError:
                one_year_ago = now.replace(year=now.year - 1, day=28)
            s_date = one_year_ago.strftime("%Y%m%d")

        params = {
            "SHT_CD": formatted_code,
            "GB1": "1",
            "F_DT": s_date,
            "T_DT": e_date,
            "HIGH_GB": "1",
            "CTS": ""
        }
        return self._request("GET", path, tr_id, params=params)

# =========================================================================
# Main test execution block
# =========================================================================
if __name__ == "__main__":
    APP_KEY = "YOUR_APP_KEY"
    APP_SECRET = "YOUR_APP_SECRET"
    CANO = "12345678"          # First 8 digits of account number
    ACNT_PRDT_CD = "01"        # Account product code
    IS_DEMO = True   

    print(i18n.localize("=== 한국투자증권 API 클라이언트 초기화 ===", "=== Initializing Korea Investment & Securities API client ==="))
    client = KISTradingDirectClient(
        app_key="",
        app_secret="",
        cano="",
        acnt_prdt_cd="01",
        is_demo=False
    )

    # print("--- 1. Daily chart lookup (Samsung Electronics 20260101~20260131) ---")
    # daily_chart = client.inquire_daily_itemchartprice("005930", "20260101", "20260131")
    # print("Daily chart response summary:", daily_chart)

    # print("\n--- 2. Intraday hourly/minute chart lookup (Samsung Electronics) ---")
    # time_chart = client.inquire_time_itemchartprice("005930", "153000")
    # print("Minute chart response summary:", time_chart)

    # print("\n--- 3. Daily execution history lookup (20260101~20260131) ---")
    # daily_ccld = client.inquire_daily_ccld("20260101", "20260131")
    # print("Execution history response summary:", daily_ccld)

    # print("\n--- 4. Buyable quantity lookup (Samsung Electronics, based on 70,000 KRW) ---")
    # psbl_order = client.inquire_psbl_order("005930", price=70000, buy_sell_dvsn="02")
    # print("Buyable quantity response summary:", psbl_order, psbl_order)

    # print("--- Samsung Electronics 1-share market buy order test ---")
    # order_res = client.order_cash(
    #     stock_code="005930",
    #     qty=1,
    #     price=0,         # Market price input is 0
    #     buy_sell="BUY",
    #     ord_dvsn="01"    # 01: market price
    # )
    # print("Order response result:\n", json.dumps(order_res, indent=2, ensure_ascii=False))

    # print("--- Samsung Electronics related news title lookup ---")
    # news_res = client.inquire_stock_news_title(stock_code="005930")
    # print("News response summary:\n", json.dumps(news_res, indent=2, ensure_ascii=False))

    print(i18n.localize("\n--- 1. [가치지표] 삼성전자 재무비율 조회 (PER, PBR, ROE 등) ---", "\n--- 1. [Valuation] Samsung Electronics financial ratios (PER, PBR, ROE, etc.) ---"))
    fin_ratio = client.inquire_financial_ratio("005930")
    print(i18n.localize("재무비율 응답 요약:\n", "Financial ratio response summary:\n"), json.dumps(fin_ratio, indent=2, ensure_ascii=False))

    print(i18n.localize("\n--- 2. [재무상태] 삼성전자 대차대조표 조회 (자본/부채) ---", "\n--- 2. [Financial Position] Samsung Electronics balance sheet (assets/liabilities) ---"))
    balance_sheet = client.inquire_balance_sheet("005930")
    print(i18n.localize("대차대조표 응답 요약:\n", "Balance sheet response summary:\n"), json.dumps(balance_sheet, indent=2, ensure_ascii=False))

    print(i18n.localize("\n--- 3. [손익실적] 삼성전자 손익계산서 조회 (매출/영업이익) ---", "\n--- 3. [Income Statement] Samsung Electronics income statement (revenue/operating profit) ---"))
    income_stmt = client.inquire_income_statement("005930")
    print(i18n.localize("손익계산서 응답 요약:\n", "Income statement response summary:\n"), json.dumps(income_stmt, indent=2, ensure_ascii=False))

    print(i18n.localize("\n--- 4. [배당정보] 삼성전자 배당 정보 조회 ---", "\n--- 4. [Dividend Info] Samsung Electronics dividend information ---"))
    dividend_info = client.inquire_dividend_info("005930")
    print(i18n.localize("배당정보 응답 요약:\n", "Dividend info response summary:\n"), json.dumps(dividend_info, indent=2, ensure_ascii=False))
