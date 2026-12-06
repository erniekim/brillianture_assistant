import mysql.connector
from db import get_connection
from typing import List, Optional
from datetime import datetime

# Import MySQL-compatible models (existing models can be used as-is)
from .ingredient_models import Ingredient, Transaction, TransactionType

def _row_to_ingredient(row: tuple) -> Ingredient:
    """Convert a DB row to an Ingredient object"""
    return Ingredient(
        id=row[0], name=row[1], unit=row[2],
        current_quantity=float(row[3]), min_quantity=float(row[4]),
        category=row[5], expiry_date=row[6].strftime("%Y-%m-%d") if row[6] else "",
        created_at=row[7].isoformat() if hasattr(row[7], 'isoformat') else str(row[7]),
        updated_at=row[8].isoformat() if hasattr(row[8], 'isoformat') else str(row[8])
      )


def _row_to_transaction(row: tuple) -> Transaction:
    """Convert a DB row to a Transaction object"""
    return Transaction(
        id=row[0], ingredient_id=row[1], type=row[2],
        quantity=float(row[3]), timestamp=row[4].isoformat() if hasattr(row[4], 'isoformat') else str(row[4]), note=row[5]
      )


# ==================== Ingredient CRUD ====================

def add_ingredient(name: str, unit: str = "pcs", current_quantity: float = 0.0,
                   min_quantity: float = 1.0, category: str = "기타",
                   expiry_date: str = "") -> Ingredient:
    """Add a new ingredient (expiry_date required)"""
    if not expiry_date:
        raise ValueError("expiry_date is required.")
    now = datetime.now()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            INSERT INTO ingredients (name, unit, current_quantity, min_quantity, category, expiry_date, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
          """, (name, unit, current_quantity, min_quantity, category, expiry_date, now, now))
        conn.commit()
        ingredient_id = cursor.lastrowid
        return get_ingredient_by_id(ingredient_id)
    except MySQLError as e:
        conn.rollback()
        if "Duplicate entry" in str(e):
            raise ValueError(f"Ingredient '{name}' already exists.")
        raise ValueError(f"Failed to add ingredient: {e}")
    finally:
        cursor.close()
        conn.close()


def get_ingredient_by_id(ingredient_id: int) -> Optional[Ingredient]:
    """Get an ingredient by ID"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT * FROM ingredients WHERE id = %s", (ingredient_id,))
        row = cursor.fetchone()
        if row:
            return _row_to_ingredient(row)
        return None
    finally:
        cursor.close()
        conn.close()


def get_all_ingredients() -> List[Ingredient]:
    """Get all ingredients"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT * FROM ingredients ORDER BY name")
        rows = cursor.fetchall()
        return [_row_to_ingredient(row) for row in rows]
    finally:
        cursor.close()
        conn.close()


def get_ingredients_by_category(category: str) -> List[Ingredient]:
    """Get ingredients by category"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT * FROM ingredients WHERE category = %s ORDER BY name", (category,))
        rows = cursor.fetchall()
        return [_row_to_ingredient(row) for row in rows]
    finally:
        cursor.close()
        conn.close()


def update_ingredient(ingredient_id: int, **kwargs) -> Optional[Ingredient]:
    """
    Update ingredient information (partial update).
    Supported fields: name, unit, current_quantity, min_quantity, category, expiry_date
    Special operations: current_quantity__add, current_quantity__sub
    """
    now = datetime.now()
    allowed_fields = {"name", "unit", "current_quantity", "min_quantity", "category", "expiry_date"}

      # Handle special operations
    add_amount = kwargs.pop("current_quantity__add", None)
    sub_amount = kwargs.pop("current_quantity__sub", None)

    update_fields = {k: v for k, v in kwargs.items() if k in allowed_fields}
    update_fields["updated_at"] = now

      # Check current stock (for add/sub operations)
    existing = get_ingredient_by_id(ingredient_id)
    if not existing:
        return None

    if add_amount is not None:
        update_fields["current_quantity"] = existing.current_quantity + add_amount
    if sub_amount is not None:
        update_fields["current_quantity"] = existing.current_quantity - sub_amount
        if update_fields["current_quantity"] < 0:
            raise ValueError("Insufficient stock. Cannot reduce below zero.")

    if not update_fields or (update_fields == {"updated_at": now}):
        return existing

    set_clause = ", ".join(f"{k} = %s" for k in update_fields.keys())
    values = list(update_fields.values()) + [ingredient_id]

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(f"UPDATE ingredients SET {set_clause} WHERE id = %s", values)
        conn.commit()
        return get_ingredient_by_id(ingredient_id)
    except MySQLError as e:
        conn.rollback()
        raise ValueError(f"Update failed: {e}")
    finally:
        cursor.close()
        conn.close()


def delete_ingredient(ingredient_id: int) -> bool:
    """Delete an ingredient"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM ingredients WHERE id = %s", (ingredient_id,))
        conn.commit()
        deleted = cursor.rowcount > 0
        return deleted
    finally:
        cursor.close()
        conn.close()


def get_low_stock_ingredients() -> List[Ingredient]:
    """List of ingredients whose stock is at or below the minimum threshold"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT * FROM ingredients WHERE current_quantity <= min_quantity ORDER BY name")
        rows = cursor.fetchall()
        return [_row_to_ingredient(row) for row in rows]
    finally:
        cursor.close()
        conn.close()


def get_expired_ingredients() -> List[Ingredient]:
    """List of expired ingredients"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT * FROM ingredients WHERE expiry_date < CURDATE() ORDER BY expiry_date")
        rows = cursor.fetchall()
        return [_row_to_ingredient(row) for row in rows]
    finally:
        cursor.close()
        conn.close()


# ==================== Transaction CRUD ====================

def add_transaction(ingredient_id: int, tx_type: str, quantity: float, note: str = "") -> Transaction:
    """Add a transaction record (inbound/outbound)"""
    now = datetime.now()

      # Update stock
    if tx_type == TransactionType.IN.value:
        update_ingredient(ingredient_id, current_quantity__add=quantity)
    elif tx_type == TransactionType.OUT.value:
        update_ingredient(ingredient_id, current_quantity__sub=quantity)
    else:
        raise ValueError("Transaction type must be 'in' or 'out'.")

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            INSERT INTO transactions (ingredient_id, type, quantity, timestamp, note)
            VALUES (%s, %s, %s, %s, %s)
          """, (ingredient_id, tx_type, quantity, now, note))
        conn.commit()
        transaction_id = cursor.lastrowid
        return Transaction(
            id=transaction_id, ingredient_id=ingredient_id, type=tx_type,
            quantity=quantity, timestamp=now.isoformat(), note=note
          )
    finally:
        cursor.close()
        conn.close()


def get_transactions_by_ingredient(ingredient_id: int) -> List[Transaction]:
    """Get transaction records for a specific ingredient"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
              "SELECT * FROM transactions WHERE ingredient_id = %s ORDER BY timestamp DESC",
              (ingredient_id,)
          )
        rows = cursor.fetchall()
        return [_row_to_transaction(row) for row in rows]
    finally:
        cursor.close()
        conn.close()


def get_all_transactions() -> List[Transaction]:
    """Get all transaction records"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT * FROM transactions ORDER BY timestamp DESC")
        rows = cursor.fetchall()
        return [_row_to_transaction(row) for row in rows]
    finally:
        cursor.close()
        conn.close()