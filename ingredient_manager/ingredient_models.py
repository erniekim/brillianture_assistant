"""
Ingredients Manager - Data Models
재고 관리 시스템의 핵심 데이터 모델 정의
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
from enum import Enum


class TransactionType(str, Enum):
    """거래 유형: 입고(In) / 출고(Out)"""
    IN = "in"
    OUT = "out"


class Unit(str, Enum):
    """재고 단위"""
    KG = "kg"
    G = "g"
    L = "l"
    ML = "ml"
    PCS = "pcs"
    BOX = "box"
    BAG = "bag"
    BOTTLE = "bottle"
    CAN = "can"


@dataclass
class Ingredient:
    """
    재료 모델
      - name: 재료명
      - unit: 측정 단위
      - current_quantity: 현재 재고 수량
      - min_quantity: 최소 재고 기준 (이보다 낮으면 알림)
      - category: 카테고리 (예: 채소, 과일, 육류, 유제품, 양념 등)
      - expiry_date: 유통기한 (YYYY-MM-DD 형식, 필수)
      - created_at: 생성 일시
      - updated_at: 최종 수정 일시
    """
    id: Optional[int] = None
    name: str = ""
    unit: str = Unit.PCS.value
    current_quantity: float = 0.0
    min_quantity: float = 1.0
    category: str = "기타"
    expiry_date: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def __post_init__(self):
        if not self.name:
            raise ValueError("Ingredient name is required.")
        if self.current_quantity < 0:
            raise ValueError("Current quantity cannot be negative.")
        if self.min_quantity < 0:
            raise ValueError("Minimum quantity cannot be negative.")
        if not self.expiry_date:
            raise ValueError("expiry_date is required.")
        try:
            datetime.strptime(self.expiry_date, "%Y-%m-%d")
        except ValueError:
            raise ValueError("expiry_date must be in YYYY-MM-DD format.")

    def is_low_stock(self) -> bool:
        """재고가 최소 기준 이하인지 확인"""
        return self.current_quantity <= self.min_quantity

    def is_expired(self) -> bool:
        """유통기한이 지났는지 확인"""
        return datetime.strptime(self.expiry_date, "%Y-%m-%d").date() < datetime.now().date()

    def to_dict(self) -> dict:
        """Dictionary로 변환 (JSON 직렬화용)"""
        return {
            "id": self.id,
             "name": self.name,
             "unit": self.unit,
             "current_quantity": self.current_quantity,
             "min_quantity": self.min_quantity,
              "category": self.category,
              "expiry_date": self.expiry_date,
              "created_at": self.created_at,
              "updated_at": self.updated_at,
          }

    @classmethod
    def from_dict(cls, data: dict) -> "Ingredient":
        """Dictionary에서 Ingredient 객체 생성"""
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class Transaction:
    """
    거래(입고/출고) 기록 모델
      - ingredient_id: 연결된 재료 ID
      - type: in(입고) / out(출고)
      - quantity: 거래 수량
      - timestamp: 거래 일시
      - note: 메모
    """
    id: Optional[int] = None
    ingredient_id: int = 0
    type: str = TransactionType.IN.value
    quantity: float = 0.0
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    note: str = ""

    def __post_init__(self):
        if self.quantity <= 0:
            raise ValueError("Transaction quantity must be positive.")
        if self.type not in [TransactionType.IN.value, TransactionType.OUT.value]:
            raise ValueError("Transaction type must be 'in' or 'out'.")

    def to_dict(self) -> dict:
        return {
              "id": self.id,
              "ingredient_id": self.ingredient_id,
              "type": self.type,
              "quantity": self.quantity,
              "timestamp": self.timestamp,
              "note": self.note,
          }

    @classmethod
    def from_dict(cls, data: dict) -> "Transaction":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
