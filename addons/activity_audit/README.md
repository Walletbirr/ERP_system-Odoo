# Activity Audit Trail (Odoo 18)

Append-only audit log: every create / update / delete (optionally read), plus login, logout and failed login.

Each entry has its own **Event ID** (UUID) and records: user, login, IP, session hash, user agent,
request ID, model, **Resource ID**, record name, company, and per-field old/new values.

## Use
1. Install the module. Admins get the *Audit Manager* group automatically.
2. Audit Trail > Rules > New > pick a model > **Activate**. Repeat per model.
   Activating also adds an **Audit History** entry in that model's Action menu.
3. Audit Trail > Audit Logs: filter / group by user, model, resource ID, operation, IP, session, request, day.
   Audit Trail > Field Changes: search by field name or value.

## Audit everything (default ON)
System parameter `activity_audit.audit_all = True` audits **every model of every installed module**
(create/update/delete), including modules installed later. Noisy technical models (mail.message,
ir.attachment, bus.bus...) are skipped.
- Extra exclusions: `activity_audit.exclude_models` = comma-separated model names.
- Per-model override: an active rule wins over the global mode (e.g. turn on Read logging or exclude fields).
  Untick all operations on a rule to exclude that model.
- Module install / upgrade / uninstall are logged as their own events.

## Who sees what
- **Audit Manager** (admins): all entries, Field Changes, Rules.
- **Everyone else (internal users)**: the Audit Logs tab, showing only their own activity.

## How entries are written
Entries are collected during the request and written once at the end of the transaction, merged per record:
one save / import / click = one entry per record, even if Odoo writes the record several times internally.
(Status changes made in the same save as the creation stay as their own entry.)

- **Create**: one short entry per document (no field detail). Lines created with it are not logged separately,
  so importing a 165-line trial balance gives ONE entry.
- **Edit**: field-level old/new values. Edits, additions and removals of lines (sale.order.line,
  account.move.line, ...) are logged on their parent document's entry.
- **Delete**: one entry with a full snapshot of the deleted values.
- Lines are detected automatically (many2one with ondelete=cascade + a one2many back to it).
  Override per model in Rules: *Parent Field* or *Always Log Separately*.
- **Source** column / filter: Web UI, Import, External API, System / Cron.
- Documents generated as side effects (e.g. deliveries created on confirm) remain their own entries.

## Config
- Retention: set system parameter `activity_audit.retention_days` (0 / unset = keep forever).
- Sensitive fields (password, token, secret, api_key) and binaries are logged as masked placeholders.
- One2many fields are not logged on the parent; audit the child model instead.
- Read logging only fires when a single record is read (form open).

## Notes
- Logs are written in the same transaction as the change: if the change rolls back, so does its log.
- Targets Odoo 18 (`<list>` views, `_login(credential)` signature, no `numbercall` on cron).
