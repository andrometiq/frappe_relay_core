import frappe
from frappe.model.document import Document

from relay_core.ai.persona import MAX_INSTRUCTIONS


class RelayAIPersona(Document):
    def validate(self):
        if len(self.instructions or '') > MAX_INSTRUCTIONS:
            frappe.throw(f'Use at most {MAX_INSTRUCTIONS} instruction characters')
        unset = ['is', 'not set']
        scope = {'company': self.company or unset, 'audience': self.audience or unset}
        if not frappe.db.exists(self.doctype, {**scope, 'name': ['!=', self.name or '']}):
            return
        if self.audience:
            frappe.throw('This company and audience already have a persona; change that one' if self.company
                         else 'A persona for every company and this audience already exists; change that one',
                         frappe.DuplicateEntryError)
        frappe.throw('This company already has a persona; change that one' if self.company
                     else 'A persona for every company already exists; change that one', frappe.DuplicateEntryError)
