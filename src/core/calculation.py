"""
NMS Flora - Core Calculation Engine
Implements the confirmed mandi business rules:
1. Whole 10-kg integer block reduction rule: reduction = floor(qty / 10).
   No decimal reduction (e.g., 55 kg original receives exactly 5 kg reduction).
2. Multi-bag weight string parsing (e.g. "32+35", "35+35+35+35").
3. Strict Decimal financial precision (avoids binary floating-point drift).
"""

from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from typing import Tuple, List, Union
import math
import re


def parse_bag_weights(weight_input: Union[str, float, int, Decimal]) -> Decimal:
    """
    Parses a quantity input which can be:
    - A standard number: 50, 55.5
    - A multi-bag addition expression: '32+35', '35+35+35+35', '26.5 + 52'
    Returns exact Decimal weight.
    """
    if isinstance(weight_input, Decimal):
        if weight_input <= Decimal('0'):
            raise ValueError("Weight must be greater than zero.")
        return weight_input

    str_val = str(weight_input).strip()
    if not str_val:
        raise ValueError("Quantity cannot be empty.")

    # Match allowed characters: numbers, plus, decimal point, whitespace
    if not re.match(r'^[0-9\.\+\s]+$', str_val):
        raise ValueError(f"Invalid quantity expression: '{str_val}'. Only numbers and '+' are allowed.")

    if '++' in str_val.replace(' ', '') or str_val.startswith('+') or str_val.endswith('+'):
        raise ValueError(f"Malformed quantity expression with consecutive or misplaced '+': '{str_val}'")

    parts = [p.strip() for p in str_val.split('+')]
    if not parts or any(not p for p in parts):
        raise ValueError(f"Invalid quantity expression: '{str_val}'.")

    total = Decimal('0.000')
    for part in parts:
        try:
            val = Decimal(part)
            if val < Decimal('0'):
                raise ValueError("Bag weight cannot be negative.")
            total += val
        except InvalidOperation:
            raise ValueError(f"Invalid numeric value '{part}' in quantity expression.")

    if total <= Decimal('0'):
        raise ValueError("Total quantity must be greater than zero.")

    # Return normalized to 3 decimal places for weights
    return total.quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)


def calculate_reduction(original_quantity: Decimal) -> Decimal:
    """
    Calculates reduction in whole 10-kg blocks (integer floor):
    reduction = floor(original_quantity / 10)
    
    Examples:
    - 0 to 9.999 kg   -> 0 kg reduction
    - 10 to 19.999 kg -> 1 kg reduction (e.g. 10 kg -> 1, 18 kg -> 1)
    - 50 to 59.999 kg -> 5 kg reduction (e.g. 50 kg -> 5, 55 kg -> 5, 59 kg -> 5)
    - 60 to 69.999 kg -> 6 kg reduction
    """
    if original_quantity < Decimal('0'):
        raise ValueError("Original quantity cannot be negative.")
    
    # Integer floor of quantity / 10
    blocks = int(original_quantity // Decimal('10'))
    return Decimal(blocks).quantize(Decimal('0.001'))


def calculate_line_item(
    quantity_input: Union[str, float, int, Decimal],
    rate_per_unit: Union[str, float, int, Decimal],
    apply_reduction: bool = True
) -> dict:
    """
    Calculates the line item:
    - original_quantity (parsed from bag expressions like '32+35' or plain numbers)
    - reduction_quantity: whole 10-kg blocks if apply_reduction=True, else 0 (when client inputs lessed qty)
    - billable_quantity = original_quantity - reduction_quantity
    - rate_per_unit
    - amount = billable_quantity * rate_per_unit (rounded to 2 decimal places)
    """
    orig_qty = parse_bag_weights(quantity_input)
    
    try:
        rate = Decimal(str(rate_per_unit)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise ValueError(f"Invalid rate per unit: '{rate_per_unit}'")

    if rate < Decimal('0'):
        raise ValueError("Rate per unit cannot be negative.")

    if apply_reduction:
        reduction = calculate_reduction(orig_qty)
        billable_qty = (orig_qty - reduction).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)
        policy = 'WHOLE_10KG_BLOCK_FLOOR_V1'
    else:
        reduction = Decimal('0.000')
        billable_qty = orig_qty.quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)
        policy = 'DIRECT_LESSED_QTY_V1'
    
    # Amount calculation
    amount = (billable_qty * rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    return {
        'original_quantity': orig_qty,
        'reduction_quantity': reduction,
        'billable_quantity': billable_qty,
        'rate_per_unit': rate,
        'amount': amount,
        'calculation_policy': policy
    }

