from odoo import models
from odoo.exceptions import UserError


class SaleReport(models.Model):
    _inherit = "sale.report"

    def _select_sale(self):
        query = super()._select_sale()
        old = "s.date_order AS date"
        if old not in query:
            # Fail loudly instead of silently reporting the wrong date.
            raise UserError("sales_order_date: report date column not found.")
        return query.replace(old, "COALESCE(s.sales_date, s.date_order) AS date")

    def _group_by_sale(self):
        return super()._group_by_sale() + ", s.sales_date"
