import logging

from odoo import _, models

_logger = logging.getLogger(__name__)


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    def _audit_module_event(self, operation):
        verbs = {'module_install': _('Installed'), 'module_upgrade': _('Upgraded'),
                 'module_uninstall': _('Uninstalled')}
        try:
            with self.env.cr.savepoint():       # a failed log must not abort the whole transaction
                for module in self:
                    version = module.installed_version
                    summary = '%s module %s (%s)%s' % (
                        verbs.get(operation, operation), module.shortdesc or module.name, module.name,
                        _(', version %s', version) if version else '')
                    self.env['audit.log']._record(
                        operation, 'ir.module.module', [module.id], {module.id: module.name},
                        summary=summary[:250])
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
