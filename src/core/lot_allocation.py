"""
NMS Flora - Customer Lot Inward & Multi-Dealer Split Allocation Engine
Implements:
1. Validation that sum of dealer allocations equals inward customer lot weight.
2. Automatic handling of unsold/leftover stock at Rate = 0.00, Amount = 0.00.
3. Dealer reduction calculation for each allocation line (whole 10-kg block rule).
4. Auto-generation of individual dealer billing lines and customer ledger record.
"""

from decimal import Decimal, ROUND_HALF_UP
from typing import List, Dict, Any, Optional
from core.calculation import parse_bag_weights, calculate_reduction, calculate_line_item


class LotAllocationError(ValueError):
    """Raised when lot allocation validation fails."""
    pass


class LotAllocationManager:
    """Manages the distribution of a single customer inward flower lot to multiple dealers."""

    @staticmethod
    def process_lot_split(
        customer_id: str,
        customer_name: str,
        flower_id: str,
        flower_name: str,
        inward_quantity_input: Any,
        dealer_allocations: List[Dict[str, Any]],
        auto_balance_unsold: bool = True
    ) -> Dict[str, Any]:
        """
        Processes and validates lot distribution.
        
        dealer_allocations is a list of dicts:
        [
            {
                'dealer_id': 'd1',
                'dealer_name': 'Vinod Marya',
                'quantity': '20',
                'rate': 120.00,
                'payment_type': 'CREDIT'  # or 'CASH'
            },
            ...
        ]
        """
        total_inward = parse_bag_weights(inward_quantity_input)
        customer_reduction = calculate_reduction(total_inward)
        customer_net_qty = total_inward - customer_reduction

        processed_dealer_lines = []
        allocated_sum = Decimal('0.000')
        customer_total_realization = Decimal('0.00')

        for idx, item in enumerate(dealer_allocations, start=1):
            dealer_id = item.get('dealer_id', '').strip()
            dealer_name = item.get('dealer_name', '').strip()
            if not dealer_id or not dealer_name:
                raise LotAllocationError(f"Allocation #{idx}: dealer_id and dealer_name are required.")

            qty_val = parse_bag_weights(item.get('quantity', 0))
            allocated_sum += qty_val

            rate_raw = item.get('rate', 0)
            line_calc = calculate_line_item(qty_val, rate_raw)

            payment_type = str(item.get('payment_type', 'CREDIT')).upper()
            if payment_type not in ('CASH', 'CREDIT'):
                raise LotAllocationError(f"Allocation #{idx}: payment_type must be CASH or CREDIT.")

            line_record = {
                'line_number': idx,
                'dealer_id': dealer_id,
                'dealer_name': dealer_name,
                'allocated_quantity': line_calc['original_quantity'],
                'dealer_reduction': line_calc['reduction_quantity'],
                'dealer_billable_qty': line_calc['billable_quantity'],
                'rate_per_unit': line_calc['rate_per_unit'],
                'amount': line_calc['amount'],
                'payment_type': payment_type,
                'bill_status': 'PENDING',
                'is_unsold': False
            }
            processed_dealer_lines.append(line_record)
            customer_total_realization += line_calc['amount']

        # Check balance
        remaining_balance = total_inward - allocated_sum

        if remaining_balance < Decimal('0.000'):
            raise LotAllocationError(
                f"Over-allocated: Total inward is {total_inward} kg, but allocated {allocated_sum} kg "
                f"(exceeded by {abs(remaining_balance)} kg)."
            )

        if remaining_balance > Decimal('0.000'):
            if auto_balance_unsold:
                # Add unsold stock line @ Rate 0.00
                unsold_calc = calculate_line_item(remaining_balance, 0)
                unsold_record = {
                    'line_number': len(processed_dealer_lines) + 1,
                    'dealer_id': 'SYSTEM_UNSOLD',
                    'dealer_name': '[UNSOLD / SPOILAGE]',
                    'allocated_quantity': unsold_calc['original_quantity'],
                    'dealer_reduction': Decimal('0.000'),
                    'dealer_billable_qty': unsold_calc['original_quantity'],
                    'rate_per_unit': Decimal('0.00'),
                    'amount': Decimal('0.00'),
                    'payment_type': 'CASH',
                    'bill_status': 'SETTLED',
                    'is_unsold': True
                }
                processed_dealer_lines.append(unsold_record)
                allocated_sum += remaining_balance
                remaining_balance = Decimal('0.000')
            else:
                raise LotAllocationError(
                    f"Under-allocated: Total inward is {total_inward} kg, but only {allocated_sum} kg allocated. "
                    f"Remaining {remaining_balance} kg must be allocated or marked as unsold."
                )

        return {
            'customer_id': customer_id,
            'customer_name': customer_name,
            'flower_id': flower_id,
            'flower_name': flower_name,
            'total_inward_quantity': total_inward,
            'customer_reduction': customer_reduction,
            'customer_net_quantity': customer_net_qty,
            'total_allocated_quantity': allocated_sum,
            'remaining_balance': remaining_balance,
            'customer_realization_amount': customer_total_realization,
            'dealer_allocations': processed_dealer_lines,
            'is_fully_balanced': (allocated_sum == total_inward)
        }
