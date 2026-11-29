import frappe
from frappe import _

no_cache = 1

def get_context(context):
    context.no_cache = 1
    user = frappe.session.user
    is_authenticated = bool(user and user != "Guest")
    
    context.is_authenticated = is_authenticated
    context.user = user
    
    if is_authenticated:
        context.session_id = getattr(frappe.session, 'sid', '')
        context.user_fullname = frappe.utils.get_fullname(user) or user
        roles = frappe.get_roles(user)
        display_roles = [r for r in roles if r not in ["All", "Guest", "Blogger", "Customer", "Supplier"]]
        context.user_roles = display_roles[:3] if display_roles else ["User"]
        context.voice_admin = user == "Administrator" or "System Manager" in frappe.get_roles(user)
    else:
        context.session_id = ""
        context.user_fullname = None
        context.user_roles = []
        context.voice_admin = False
    
    context.app_name = "Orbis ERP | Orbis Car Manufacturing (Pvt.) Ltd."
    context.title = "OrbisERP"
    context.csrf_token = frappe.sessions.get_csrf_token()
    return context
