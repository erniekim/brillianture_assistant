from typing import List, Dict, Optional
from .ingredient_database import (
    add_ingredient, get_ingredient_by_id, get_all_ingredients,
    get_ingredients_by_category, update_ingredient, delete_ingredient,
    get_low_stock_ingredients, get_expired_ingredients,
    add_transaction, get_transactions_by_ingredient,
    get_all_transactions
)
from .ingredient_models import Ingredient, Transaction, TransactionType


class InventoryService:
    """재고 관리 서비스"""

    def add_new_ingredient(self, name: str, unit: str = "pcs",
                           current_quantity: float = 0.0,
                           min_quantity: float = 1.0,
                           category: str = "기타",
                           expiry_date: str = "") -> Ingredient:
        """새 재료 등록 (expiry_date 필수)"""
        if not expiry_date:
            raise ValueError("expiry_date is required when adding a new ingredient.")
        return add_ingredient(name, unit, current_quantity, min_quantity, category, expiry_date)

    def get_ingredient(self, ingredient_id: int) -> Optional[Ingredient]:
        """재료 조회"""
        return get_ingredient_by_id(ingredient_id)

    def list_all_ingredients(self) -> List[Ingredient]:
        """모든 재료 목록"""
        return get_all_ingredients()

    def list_by_category(self, category: str) -> List[Ingredient]:
        """카테고리별 재료 목록"""
        return get_ingredients_by_category(category)

    def update_ingredient_info(self, ingredient_id: int, **kwargs) -> Optional[Ingredient]:
        """재료 정보 수정"""
        return update_ingredient(ingredient_id, **kwargs)

    def remove_ingredient(self, ingredient_id: int) -> bool:
        """재료 삭제"""
        return delete_ingredient(ingredient_id)

    def get_low_stock_report(self) -> List[Ingredient]:
        """부족 재고 보고서"""
        return get_low_stock_ingredients()

    def get_expired_report(self) -> List[Ingredient]:
        """유통기한 지난 재료 보고서"""
        return get_expired_ingredients()

    def receive_stock(self, ingredient_id: int, quantity: float, note: str = "") -> Transaction:
        """입고 처리"""
        ingredient = get_ingredient_by_id(ingredient_id)
        if not ingredient:
            raise ValueError(f"Ingredient with id {ingredient_id} not found.")
        return add_transaction(ingredient_id, TransactionType.IN.value, quantity, note)

    def consume_stock(self, ingredient_id: int, quantity: float, note: str = "") -> Transaction:
        """출고(사용) 처리"""
        ingredient = get_ingredient_by_id(ingredient_id)
        if not ingredient:
            raise ValueError(f"Ingredient with id {ingredient_id} not found.")
        if ingredient.current_quantity < quantity:
            raise ValueError(
                f"Insufficient stock. Current: {ingredient.current_quantity}, Requested: {quantity}"
              )
        return add_transaction(ingredient_id, TransactionType.OUT.value, quantity, note)

    def get_transaction_history(self, ingredient_id: int) -> List[Transaction]:
        """재료별 거래 내역 조회"""
        return get_transactions_by_ingredient(ingredient_id)

    def get_all_transactions(self) -> List[Transaction]:
        """모든 거래 내역 조회"""
        return get_all_transactions()

    def get_inventory_summary(self) -> Dict:
        """전체 재고 요약"""
        all_ingredients = get_all_ingredients()
        low_stock = get_low_stock_ingredients()
        expired = get_expired_ingredients()

        total_items = len(all_ingredients)
        low_stock_count = len(low_stock)
        expired_count = len(expired)
        categories = {}
        for ing in all_ingredients:
            categories.setdefault(ing.category, []).append(ing)

        return {
              "total_items": total_items,
              "low_stock_count": low_stock_count,
              "expired_count": expired_count,
              "categories": {cat: len(items) for cat, items in categories.items()},
              "low_stock_items": [ing.name for ing in low_stock],
              "expired_items": [ing.name for ing in expired],
          }