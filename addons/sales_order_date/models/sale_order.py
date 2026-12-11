from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # No default= on purpose: existing orders stay empty on install.
    sales_date = fields.Datetime("Sales Order Date", copy=False, tracking=True)

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if "sales_date" in fields_list:
            vals.setdefault("sales_date", fields.Datetime.now())
        return vals

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == "form":
            group = "//group[@name='order_details']"
            nodes = arch.xpath(
                f"{group}//field[@name='validity_date']"
                f" | {group}//field[@name='date_order']"
                f" | {group}//label[@for='date_order']"
                f" | {group}//div[label[@for='date_order']]"
            )
            for node in nodes:
                if node.get("name") == "validity_date":
                    node.set("invisible", "1")
                else:
                    # Old orders (no sales_date) keep showing their own date.
                    old = node.get("invisible")
                    node.set("invisible", f"({old}) or sales_date" if old else "sales_date")
        return arch, view
