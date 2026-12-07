import logging

from odoo import models

_logger = logging.getLogger(__name__)


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    def _audit_module_event(self, operation):
        try:
            with self.env.cr.savepoint():       # a failed log must not abort the whole transaction
                self.env['audit.log']._record(
                    operation, 'ir.module.module', self.ids, {m.id: m.name for m in self})
        except Exception:
            _logger.exception("audit: could not log module event")

    def button_immediate_install(self):
        self._audit_module_event('module_install')
        return super().button_immediate_install()

    def button_immediate_upgrade(self):
        self._audit_module_event('module_upgrade')
        return super().button_immediate_upgrade()

    def button_immediate_uninstall(self):
        self._audit_module_event('module_uninstall')
        return super().button_immediate_uninstall()
