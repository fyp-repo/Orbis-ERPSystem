import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ai.erp_tools import execute_tool
from app.ai.reasoning_engine import reasoning_engine
from app.core.security import get_user_department_summary

def test_department_tools():
    print("=" * 80)
    print("TESTING ERP TOOLS ACROSS ALL DEPARTMENTS")
    print("=" * 80)

    users_and_tools = [
        # Sales
        ('sales.officer@orbis.test', 'list_sales_orders', {}),
        ('sales.officer@orbis.test', 'list_customers', {}),
        ('sales.officer@orbis.test', 'list_quotations', {}),
        # Purchase
        ('purchase.officer@orbis.test', 'list_purchase_orders', {}),
        ('purchase.officer@orbis.test', 'list_suppliers', {}),
        ('purchase.officer@orbis.test', 'get_pending_purchase_orders', {}),
        # Stock
        ('storekeeper@orbis.test', 'get_stock_balance', {}),
        ('storekeeper@orbis.test', 'list_warehouses', {}),
        # Manufacturing
        ('production.manager@orbis.test', 'list_work_orders', {}),
        ('production.manager@orbis.test', 'get_production_status', {}),
        ('production.manager@orbis.test', 'list_boms', {}),
        # Quality
        ('production.manager@orbis.test', 'list_quality_inspections', {}),
        # Finance
        ('finance.officer@orbis.test', 'list_sales_invoices', {}),
        ('finance.officer@orbis.test', 'get_financial_summary', {}),
        # HR
        ('hr.manager@orbis.test', 'list_employees', {}),
        ('hr.manager@orbis.test', 'get_attendance_records', {}),
    ]

    for user, tool, args in users_and_tools:
        dept = get_user_department_summary(user).get("department")
        res = execute_tool(tool, args, user)
        s = res.get("success")
        cnt = res.get("count", res.get("total_quantity", 0))
        msg = res.get("message", "OK" if s else "FAIL")
        print(f"[{dept}] {user} -> {tool}: success={s}, count={cnt}, msg={msg}")

def test_department_queries():
    print("\n" + "=" * 80)
    print("TESTING REASONING ENGINE CONVERSATIONAL QUERIES")
    print("=" * 80)

    test_queries = [
        # Sales
        ('sales.officer@orbis.test', 'Show my sales orders'),
        ('sales.officer@orbis.test', 'Find customer Ahmed'),
        ('sales.officer@orbis.test', 'List all quotations'),
        # Purchase
        ('purchase.officer@orbis.test', 'Show pending purchase orders'),
        ('purchase.officer@orbis.test', 'List all suppliers'),
        ('purchase.officer@orbis.test', 'Show purchase orders'),
        # Stock
        ('storekeeper@orbis.test', 'Check stock balance'),
        ('storekeeper@orbis.test', 'List all warehouses'),
        # Manufacturing
        ('production.manager@orbis.test', 'Show production status'),
        ('production.manager@orbis.test', 'List work orders'),
        ('production.manager@orbis.test', 'Show bills of materials'),
        ('production.manager@orbis.test', 'Show quality inspections'),
        # Finance
        ('finance.officer@orbis.test', 'Show sales invoices'),
        ('finance.officer@orbis.test', 'Show financial summary'),
        # HR
        ('hr.manager@orbis.test', 'List all employees'),
        ('hr.manager@orbis.test', 'Check attendance records'),
        # Cross-department RBAC denials
        ('sales.officer@orbis.test', 'Show pending purchase orders'),  # Sales trying Purchase -> should DENY
        ('purchase.officer@orbis.test', 'List all employees'),         # Purchase trying HR -> should DENY
        ('storekeeper@orbis.test', 'Show sales invoices'),            # Stock trying Finance -> should DENY
    ]

    for user, query in test_queries:
        res = reasoning_engine.process_query(query, user)
        intent = res.get("intent")
        status = res.get("status", "success")
        resp = res.get("response_text", "")[:90]
        print(f"[{user}] '{query}' -> intent={intent}, status={status}, resp={resp}")

if __name__ == "__main__":
    test_department_tools()
    test_department_queries()

