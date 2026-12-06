import json
import time
import requests
from typing import Dict, Any, Optional

import i18n

class KISTradingMCPTool:
    """한국투자증권 KIS Trading MCP 서버와 통신하여 잔고, 시세, 뉴스, 차트, 매매를 처리하는 에이전트 전용 툴 클래스"""

    def __init__(self, base_url: str = "http://localhost:7777", auth_token: str = "", min_delay_sec: float = 0.8):
        self.base_url = base_url.rstrip("/")
        self.auth_token = auth_token
        self.min_delay_sec = min_delay_sec  # Default call interval wait time
        self.last_call_time = 0.0          # Record time of last API call completion

    def _apply_rate_limit(self):
        """API 연쇄 호출 시 최소 대기 시간을 보장하는 내부 메서드"""
        elapsed_time = time.time() - self.last_call_time
        if elapsed_time < self.min_delay_sec:
            time.sleep(self.min_delay_sec - elapsed_time)

    def _execute_mcp_call(self, tool_name: str, api_type: str, params: Dict[str, Any], max_retries: int = 3) -> Dict[str, Any]:
        """
        MCP 핸드셰이크 수행 및 단일 Tool Call 실행 공통 내부 메서드
        - API 오류 발생 시 지수 백오프(Exponential Backoff) 방식으로 최대 3회 재시도합니다.
        """
        retry_delay = 1.0  # Initial retry wait time (1 sec)

        for attempt in range(1, max_retries + 1):
            # 0. Ensure minimum interval from previous API call
            self._apply_rate_limit()
            
            session = requests.Session()
            session.headers.update({
                "Authorization": f"Bearer {self.auth_token}",
                "Content-Type": "application/json"
            })

            sse_url = f"{self.base_url}/sse"

            try:
                # 1. Open SSE stream
                sse_res = session.get(
                    sse_url, 
                    headers={"Accept": "text/event-stream"}, 
                    stream=True, 
                    timeout=15
                )
                sse_res.raise_for_status()

                lines_iterator = sse_res.iter_lines()

                # 2. Parse session_endpoint from first event
                session_endpoint = None
                for line in lines_iterator:
                    if line:
                        decoded = line.decode('utf-8')
                        if decoded.startswith("data:"):
                            session_endpoint = decoded.replace("data:", "").strip()
                            break

                if not session_endpoint:
                    raise Exception("Failed to establish SSE session endpoint.")

                post_url = f"{self.base_url}{session_endpoint}"

                # 3. MCP Handshake: initialize
                init_payload = {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "chat-agent-tool", "version": "1.0.0"}
                    }
                }
                res = session.post(post_url, json=init_payload, timeout=10)
                res.raise_for_status()

                # 4. MCP Handshake: notifications/initialized
                initialized_payload = {
                    "jsonrpc": "2.0",
                    "method": "notifications/initialized"
                }
                res = session.post(post_url, json=initialized_payload, timeout=10)
                res.raise_for_status()

                # 5. Execute Tool Call (id: 2)
                call_payload = {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": tool_name,
                        "arguments": {
                            "api_type": api_type,
                            "params": params
                        }
                    }
                }
                res = session.post(post_url, json=call_payload, timeout=10)
                res.raise_for_status()

                # 6. Receive SSE response
                for line in lines_iterator:
                    if line:
                        decoded = line.decode('utf-8')
                        if decoded.startswith("data:"):
                            raw_data = decoded.replace("data:", "").strip()
                            try:
                                json_data = json.loads(raw_data)
                                if json_data.get("id") == 2:
                                    if "result" in json_data:
                                        return json_data["result"]
                                    elif "error" in json_data:
                                        # On MCP-level error, raise exception to trigger retry logic
                                        raise Exception(f"MCP API Error: {json_data['error']}")
                                    return json_data
                            except json.JSONDecodeError:
                                continue

                raise Exception("No response received from MCP server for tool call.")

            except Exception as e:
                # Handle attempt failure
                if attempt == max_retries:
                    return {"error": i18n.localize(f"[최대 재시도 초과 ({max_retries}회)] {str(e)}", f"[Max retries exceeded ({max_retries})] {str(e)}")}
                
                # Exponential backoff wait (1s -> 2s -> 4s)
                time.sleep(retry_delay)
                retry_delay *= 2.0

            finally:
                self.last_call_time = time.time()
                session.close()

    # =========================================================================
    # Agent public API methods
    # =========================================================================

    def inquire_stock_balance(self, env_dv: str = "demo", inqr_dvsn: str = "01") -> Dict[str, Any]:
        """국내 주식 계좌의 잔고, 보유 종목 및 평가 현황을 조회합니다."""
        params = {
            "env_dv": env_dv,
            "afhr_flpr_yn": "N",
            "inqr_dvsn": inqr_dvsn,
            "unpr_dvsn": "01",
            "fund_sttl_icld_yn": "N",
            "fncg_amt_auto_rdpt_yn": "N",
            "prcs_dvsn": "00"
        }
        return self._execute_mcp_call("domestic_stock", "inquire_balance", params)

    def inquire_stock_price(self, stock_name: Optional[str] = None, stock_code: Optional[str] = None, env_dv: str = "demo") -> Dict[str, Any]:
        """개별 국내 주식의 현재가, 호가, 등락률 등의 시세 정보를 조회합니다."""
        target_code = stock_code or stock_name
        if not target_code:
            return {"error": i18n.localize("stock_name 또는 stock_code 중 하나는 반드시 입력해야 합니다.", "Either stock_name or stock_code must be provided.")}

        params = {
            "env_dv": env_dv,
            "fid_cond_mrkt_div_code": "J",
            "fid_input_iscd": str(target_code)
        }

        return self._execute_mcp_call("domestic_stock", "inquire_price", params)

    def inquire_daily_chartprice(self, 
                                 start_date: str, 
                                 end_date: str, 
                                 stock_name: Optional[str] = None, 
                                 stock_code: Optional[str] = None, 
                                 period_code: str = "D", 
                                 org_adj_prc: str = "1", 
                                 env_dv: str = "demo") -> Dict[str, Any]:
        """국내 주식의 일/주/월 기간별 시세를 조회합니다. (RSI 및 이동평균선 연산용)"""
        params = {
            "env_dv": env_dv,
            "fid_cond_mrkt_div_code": "J",
            "fid_input_date_1": start_date,
            "fid_input_date_2": end_date,
            "fid_period_div_code": period_code,
            "fid_org_adj_prc": org_adj_prc
        }

        if stock_name:
            params["stock_name"] = stock_name
        elif stock_code:
            params["fid_input_iscd"] = stock_code
        else:
            return {"error": i18n.localize("stock_name 또는 stock_code 중 하나는 반드시 입력해야 합니다.", "Either stock_name or stock_code must be provided.")}

        return self._execute_mcp_call("domestic_stock", "inquire_daily_itemchartprice", params)

    def inquire_time_itemchartprice(self, 
                                    stock_name: Optional[str] = None, 
                                    stock_code: Optional[str] = None, 
                                    hour_cls_code: str = "0", 
                                    env_dv: str = "demo") -> Dict[str, Any]:
        """국내 주식 당일 분봉 시세를 조회합니다."""
        params = {
            "env_dv": env_dv,
            "fid_cond_mrkt_div_code": "J",
            "fid_etc_cls_code": hour_cls_code
        }

        if stock_name:
            params["stock_name"] = stock_name
        elif stock_code:
            params["fid_input_iscd"] = stock_code
        else:
            return {"error": i18n.localize("stock_name 또는 stock_code 중 하나는 반드시 입력해야 합니다.", "Either stock_name or stock_code must be provided.")}

        return self._execute_mcp_call("domestic_stock", "inquire_time_itemchartprice", params)

    def inquire_news_title(self, news_search_keyword: str, env_dv: str = "demo") -> Dict[str, Any]:
        """종목/산업 관련 최신 뉴스 및 공시 제목을 수집합니다."""
        params = {
            "env_dv": env_dv,
            "fid_titl_cntn": news_search_keyword
        }
        return self._execute_mcp_call("domestic_stock", "news_title", params)

    def inquire_psbl_order(self, 
                           ord_unpr: int = 0, 
                           stock_name: Optional[str] = None, 
                           stock_code: Optional[str] = None, 
                           ord_dvsn: str = "01", 
                           env_dv: str = "demo") -> Dict[str, Any]:
        """매수 전 주문 가능 금액 및 수량을 조회합니다."""
        target_pdno = stock_code or stock_name
        if not target_pdno:
            return {"error": i18n.localize("stock_name 또는 stock_code 중 하나는 반드시 입력해야 합니다.", "Either stock_name or stock_code must be provided.")}

        params = {
            "env_dv": env_dv,
            "ord_unpr": str(ord_unpr),
            "ord_dvsn": ord_dvsn,
            "pdno": str(target_pdno),
            "cma_evlu_amt_icld_yn": "N",  # Required parameter added
            "ovrs_icld_yn": "N"           # Required parameter added
        }

        return self._execute_mcp_call("domestic_stock", "inquire_psbl_order", params)

    def inquire_daily_ccld(self, 
                           start_date: str = "20260701", 
                           end_date: str = "20260724", 
                           inqr_dvsn: str = "00", 
                           pd_dv: str = "inner", 
                           env_dv: str = "demo") -> Dict[str, Any]:
        """미체결 및 체결 내역을 조회합니다."""
        params = {
            "env_dv": env_dv,
            "inqr_dvsn": inqr_dvsn,
            "pd_dv": pd_dv,                  # 'inner' (intraday) or 'before' (pre-market)
            "inqr_strt_dt": start_date,      # Query start date
            "inqr_end_dt": end_date,         # Query end date
            "sll_buy_dvsn_cd": "00",         # Sell/buy division (00: all)
            "ccld_dvsn": "00",               # Execution division (00: all)
            "inqr_dvsn_3": "00"              # Query division 3 (00: all)
        }
        return self._execute_mcp_call("domestic_stock", "inquire_daily_ccld", params)

    def order_stock_cash(self, 
                         ord_dv: str, 
                         stock_name: Optional[str] = None, 
                         stock_code: Optional[str] = None, 
                         ord_qty: int = 1, 
                         ord_unpr: int = 0, 
                         ord_dvsn: str = "01", 
                         env_dv: str = "demo") -> Dict[str, Any]:
        """국내 주식 현금 매수 또는 매도 주문을 넣습니다."""
        if ord_dv not in ["buy", "sell"]:
            return {"error": i18n.localize("ord_dv는 'buy' 또는 'sell' 이어야 합니다.", "ord_dv must be either 'buy' or 'sell'.")}

        target_pdno = stock_code or stock_name
        if not target_pdno:
            return {"error": i18n.localize("stock_name 또는 stock_code 중 하나는 반드시 입력해야 합니다.", "Either stock_name or stock_code must be provided.")}

        params = {
            "env_dv": env_dv,
            "ord_dv": ord_dv,
            "pdno": str(target_pdno),
            "ord_qty": int(ord_qty),
            "ord_unpr": int(ord_unpr),
            "ord_dvsn": str(ord_dvsn)
        }

        return self._execute_mcp_call("domestic_stock", "order_cash", params)