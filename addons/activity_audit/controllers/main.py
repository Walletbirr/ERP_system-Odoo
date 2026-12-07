import logging

from odoo import http
from odoo.http import request
from odoo.addons.web.controllers.session import Session

_logger = logging.getLogger(__name__)


class AuditSession(Session):

    @http.route()
    def logout(self, redirect='/web'):
        try:
            if request.session.uid:
                with request.env.cr.savepoint():
                    request.env['audit.log']._record_event('logout')
        except Exception:
            _logger.exception("audit: could not log logout")
        return super().logout(redirect=redirect)
