import asyncio
from datetime import datetime, timedelta
from typing import Dict, Any, Callable, Optional
try:
    from stock_information.kis_api_tools import KISTradingDirectClient
except ImportError:
    from kis_api_tools import KISTradingDirectClient
import json
import os
import httpx


# ==========================================
# 1. Sector-based intrinsic value calculation strategy functions
# ==========================================

def calculate_financial_intrinsic_value(fin_info: dict, params: dict) -> float:
    """금융주 내재가치 계산: BPS * (ROE / 요구수익률)"""
    bps = float(fin_info.get("bps", 0) or 0)
    roe = float(fin_info.get("roe", 0) or 0) / 100.0
    required_return = params.get("required_return", 0.08)
    
    if required_return <= 0:
        return 0.0
    return bps * (roe / required_return)


def calculate_general_intrinsic_value(fin_info: dict, params: dict) -> float:
    """일반주 내재가치 계산: (SPS * OPM * Multiple) + Cash_Per_Share"""
    sps = float(fin_info.get("sps", 0) or 0)
    opm = float(fin_info.get("opm", 0) or 0) / 100.0
    cash_per_share = float(fin_info.get("cash_per_share", 0) or 0)
    multiple = params.get("multiple", 10.0)
    
    return (sps * opm * multiple) + cash_per_share


VALUATION_STRATEGIES: Dict[str, Callable[[dict, dict], float]] = {
    "FINANCE": calculate_financial_intrinsic_value,
    "GENERAL": calculate_general_intrinsic_value,
}


# ==========================================
# 2. Unified API collection and metric calculation functions
# ==========================================

async def calculate_buffet_metrics(
    client: KISTradingDirectClient,
    stock_code: str,
    stock_name: str,
    account_no: Optional[str] = None,
    account_code: str = "01",
    custom_params: Optional[dict] = None
) -> dict:
    """
    KIS API 데이터를 병렬 수집(계좌 잔고 포함)하고, 업종별 동적 수식을 적용하여 버핏 지표를 계산합니다.
    
    :param client: KISTradingDirectClient 인스턴스
    :param stock_code: 종목코드 (예: "005930")
    :param stock_name: 종목명 (예: "삼성전자")
    :param account_no: 계좌번호 (8자리, 미입력 시 잔고 조회 생략)
    :param account_code: 계좌상품코드 (기본값: "01")
    :param custom_params: 가치평가 조정 파라미터 (예: {"multiple": 12.0})
    """
    # 1. Date and parallel call task setup
    today_str = datetime.now().strftime("%Y%m%d")
    one_year_ago_str = (datetime.now() - timedelta(days=365)).strftime("%Y%m%d")

    price_task = asyncio.to_thread(client.inquire_stock_price, stock_code)
    fin_ratio_task = asyncio.to_thread(client.inquire_financial_ratio, stock_code)
    balance_sheet_task = asyncio.to_thread(client.inquire_balance_sheet, stock_code)
    dividend_task = asyncio.to_thread(
        client.inquire_dividend_info, 
        stock_code, 
        start_date=one_year_ago_str, 
        end_date=today_str
    )

    # Include balance lookup task when account number specified
    if account_no:
        balance_task = asyncio.to_thread(
            client.inquire_stock_balance, 
        )
        price_res, fin_res, bs_res, div_res, acc_balance_res = await asyncio.gather(
            price_task, fin_ratio_task, balance_sheet_task, dividend_task, balance_task
        )
    else:
        price_res, fin_res, bs_res, div_res = await asyncio.gather(
            price_task, fin_ratio_task, balance_sheet_task, dividend_task
        )
        acc_balance_res = {}

    # 2. Structure API collected data
    price_output = price_res.get("output", {})
    fin_output = fin_res.get("output", {})
    bs_output = bs_res.get("output", {})

    # 3. Extract holding balance info for the stock from account balance list
    balance_info = {"hldg_qty": 0, "pamt": 0.0}
    raw_holdings = acc_balance_res.get("output1", [])

    
    for item in raw_holdings:
        # KIS API balance stock code mapping (pdno or pd_code)
        item_code = item.get("pdno") or item.get("pd_code") or ""
        if item_code == stock_code:
            balance_info["hldg_qty"] = int(item.get("hldg_qty", 0) or 0)
            # Average price mapping (pamt or pavg_prc)
            balance_info["pamt"] = float(item.get("pamt", 0) or item.get("pavg_prc", 0) or 0)
            break

    # 4. Merge financial metrics and safely extract data
    # fin_output and bs_output are delivered as lists, so take the first element.
    fin_item = fin_output[0] if isinstance(fin_output, list) and len(fin_output) > 0 else (fin_output if isinstance(fin_output, dict) else {})
    latest_bs = bs_output[0] if isinstance(bs_output, list) and len(bs_output) > 0 else (bs_output if isinstance(bs_output, dict) else {})

    # BPS is extracted directly from price_output.
    bps_val = float(price_output.get("bps", 0) or 0)
    
    # Directly calculate debt ratio (lblt_rate) (total liabilities / total capital * 100)
    total_lblt = float(latest_bs.get("total_lblt", 0) or 0)
    total_cptl = float(latest_bs.get("total_cptl", 0) or 0)
    calculated_lblt_rate = (total_lblt / total_cptl * 100.0) if total_cptl > 0 else 0.0

    fin_info = {
        "bps": bps_val,
        "roe": float(fin_item.get("roe", 0) or 0),
        "sps": float(fin_item.get("sps", 0) or 0),
        "opm": float(fin_item.get("op_prfit_inm_rate", fin_item.get("opm", 0)) or 0),
        "cash_per_share": float(fin_item.get("cash_per_share", 0) or 0),
        "lblt_rate": calculated_lblt_rate
    }

    # 5. Configure default parameters
    params = {
        "required_return": 0.08,
        "multiple": 10.0,
        "max_debt_ratio": 100.0,
        "bubble_ratio_1": 1.5,
        "bubble_ratio_2": 2.0,
    }
    if custom_params:
        params.update(custom_params)

    # 6. Extract stock and balance info
    current_price = float(price_output.get("stck_prpr", 0) or 0)
    held_qty = balance_info.get("hldg_qty", 0)
    avg_buy_price = float(balance_info.get("pamt", 0) or 0)

    # 7. Sector classification and dynamic valuation
    is_financial = (
        stock_code in ["105560", "055550", "086790", "316140"] 
        or price_output.get("bstp_kor_isnm") == "금 융"
    )

    sector_type = "FINANCE" if is_financial else "GENERAL"

    strategy_fn = VALUATION_STRATEGIES.get(sector_type, calculate_general_intrinsic_value)
    intrinsic_value = strategy_fn(fin_info, params)

    # 8. Calculate safety margin and returns
    safety_margin_pct = (
        ((intrinsic_value - current_price) / intrinsic_value) * 100.0
        if intrinsic_value > 0 else 0.0
    )

    price_drop_from_avg_pct = 0.0
    if held_qty > 0 and avg_buy_price > 0:
        price_drop_from_avg_pct = ((current_price - avg_buy_price) / avg_buy_price) * 100.0

    # 9. Check financial soundness and overvaluation
    debt_ratio = fin_info["lblt_rate"]
    is_debt_ok = True if is_financial else (debt_ratio <= params["max_debt_ratio"])

    is_bubble_over_150 = current_price >= (intrinsic_value * params["bubble_ratio_1"]) if intrinsic_value > 0 else False
    is_bubble_over_200 = current_price >= (intrinsic_value * params["bubble_ratio_2"]) if intrinsic_value > 0 else False

    # 10. Return final result
    return {
        "stock_info": {
            "code": stock_code,
            "name": stock_name,
            "query_date": today_str,
            "sector_type": sector_type,
            "is_financial_stock": is_financial
        },
        "price_data": price_output,
        "balance_info": {
            "held_quantity": held_qty,
            "avg_buy_price": avg_buy_price,
            "current_price": current_price
        },
        "buffet_metrics": {
            "calculated_intrinsic_value": round(intrinsic_value, 2),
            "safety_margin_pct": round(safety_margin_pct, 2),
            "price_drop_from_avg_pct": round(price_drop_from_avg_pct, 2),
            "is_debt_ratio_safe": is_debt_ok,
            "is_overvalued_150pct": is_bubble_over_150,
            "is_overvalued_200pct": is_bubble_over_200,
            "qualitative_moat_broken": False
        },
        "raw_financials": {
            "ratios": fin_output,
            "balance_sheet": bs_output,
            "dividend_history": div_res.get("output1", [])
        }
    }

def process_stock_valuation(stock_payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    주식 원본 JSON 데이터를 파싱하여 Nimble에 전달할 State 지표를 계산합니다.
    """
    price_data = stock_payload.get("price_data", {})
    balance_info = stock_payload.get("balance_info", {})
    raw_financials = stock_payload.get("raw_financials", {})
    stock_info = stock_payload.get("stock_info", {})

    # 1. Extract price and holding info
    current_price = float(price_data.get("stck_prpr", 0.0))
    held_qty = int(balance_info.get("held_quantity", 0))
    avg_buy_price = float(balance_info.get("avg_buy_price", 0.0))

    # 2. Extract financial metrics
    eps = float(price_data.get("eps", 0.0))
    bps = float(price_data.get("bps", 0.0))

    # 3. Calculate latest debt ratio (total liabilities / total capital)
    balance_sheets = raw_financials.get("balance_sheet", [])
    debt_ratio = 0.0
    if balance_sheets:
        latest_bs = balance_sheets[0]
        total_lblt = float(latest_bs.get("total_lblt", 0.0))
        total_cptl = float(latest_bs.get("total_cptl", 1.0))
        debt_ratio = (total_lblt / total_cptl) * 100.0 if total_cptl > 0 else 0.0

    # 4. Calculate intrinsic value (ROE-based required return 8% applied)
    is_financial = stock_info.get("is_financial_stock", False)
    roe = (eps / bps * 100.0) if bps > 0 else 0.0
    
    target_discount_rate = 8.0
    intrinsic_value = bps * (roe / target_discount_rate) if target_discount_rate > 0 else bps
    intrinsic_value = max(0.0, intrinsic_value)

    # 5. Calculate safety margin and drop rate
    safety_margin_pct = 0.0
    if intrinsic_value > 0:
        safety_margin_pct = ((intrinsic_value - current_price) / intrinsic_value) * 100.0

    price_drop_from_avg_pct = 0.0
    if held_qty > 0 and avg_buy_price > 0:
        price_drop_from_avg_pct = ((current_price - avg_buy_price) / avg_buy_price) * 100.0

    # 6. Create State structure for Nimble input
    state = {
        "stock_code": stock_info.get("code"),
        "stock_name": stock_info.get("name"),
        "current_price": current_price,
        "held_quantity": held_qty,
        "avg_buy_price": avg_buy_price,
        "intrinsic_value": round(intrinsic_value, 2),
        "safety_margin_pct": round(safety_margin_pct, 2),
        "price_drop_from_avg_pct": round(price_drop_from_avg_pct, 2),
        "is_debt_ratio_safe": (debt_ratio <= 100.0) or is_financial,
        "is_overvalued_150pct": (current_price >= intrinsic_value * 1.5) if intrinsic_value > 0 else False,
        "is_overvalued_200pct": (current_price >= intrinsic_value * 2.0) if intrinsic_value > 0 else False,
        "qualitative_moat_broken": False
    }

    return state

async def execute_full_stock_valuation(
    client: KISTradingDirectClient,
    stock_code: str,
    stock_name: str,
    llm_url: str,
    llm_model: Optional[str] = None,
    account_no: Optional[str] = None,
    account_code: str = "01",
    custom_params: Optional[dict] = None
) -> Dict[str, Any]:
    """
    주식 평가 파이프라인을 순차적으로 실행합니다.
    
    1. KIS API 수집 및 기본 버핏 지표 계산 (calculate_buffet_metrics)
    2. 결과 페이로드를 파싱하여 Nimble 전달용 State 생성 (process_stock_valuation)
    
    :return: Nimble 입력용 State 데이터 구조체
    """
    # Step 1: Async API data collection and first-pass metric calculation
    raw_payload = await calculate_buffet_metrics(
        client=client,
        stock_code=stock_code,
        stock_name=stock_name,
        account_no=account_no,
        account_code=account_code,
        custom_params=custom_params
    )

    # Step 2: Convert computed payload into final State data
    financial_state = process_stock_valuation(raw_payload)

    llm_endpoint = f"{llm_url}/v1/systemone"
    final_state = await call_nimble_systemone(financial_state, endpoint_url=llm_endpoint, llm_model=llm_model)

    return final_state

async def call_nimble_systemone(
    state: Dict[str, Any],
    endpoint_url: str = "http://localhost:11434/v1/systemone",
    llm_model: Optional[str] = None
) -> Dict[str, Any]:
    """
    Nimble /v1/systemone API 규격에 맞추어 상태 판정을 요청합니다.
    """
    model = (llm_model or os.getenv("DECISION_MODEL") or "nimble").strip()
    payload = {
        "model": model,
        "state": state,
        "questions": {
            "action_stage": {
                "type": "choice",
                "instructions": "Determine the stock trading execution stage based on the state.",
                "criteria": {
                    "BUY_STAGE_1": "held_quantity is 0, safety_margin_pct is greater than or equal to 15.0, and is_debt_ratio_safe is True",
                    "BUY_STAGE_2": "held_quantity is greater than 0, price_drop_from_avg_pct is less than or equal to -10.0, and is_debt_ratio_safe is True",
                    "BUY_STAGE_3": "held_quantity is greater than 0, price_drop_from_avg_pct is less than or equal to -20.0, and is_debt_ratio_safe is True",
                    "SELL_BUBBLE": "is_overvalued_200pct is True or qualitative_moat_broken is True",
                    "HOLD": "None of the above buying or selling criteria are satisfied"
                }
            },
            "action_required": {
                "type": "choice",
                "instructions": "Specify whether immediate order execution is required.",
                "criteria": {
                    "YES": "action_stage is BUY_STAGE_1, BUY_STAGE_2, BUY_STAGE_3, or SELL_BUBBLE",
                    "NO": "action_stage is HOLD"
                }
            }
        }
    }

    headers = {"Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(endpoint_url, json=payload, headers=headers)
        response.raise_for_status()
        return response.json()